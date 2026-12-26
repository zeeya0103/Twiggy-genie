"""The Twiggy Commerce domain: search, menus, carts, previews and orders.
Every function is scoped to one user id."""
import hashlib
import json
import math
import re
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from . import config, guardrails
from .db import Cart, CartItem, Confirmation, Dish, Order, Restaurant, Session, User, now
from .schemas import CartOut, DishOut, LineOut, MenuOut, OrderOut, PreviewOut, RestaurantOut, SearchOut, UsualOut

STATUSES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
CANCELLABLE = ("PLACED", "ACCEPTED")
IST = timezone(timedelta(hours=5, minutes=30))


class CommerceError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


def distance_km(lat1, lng1, lat2, lng2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def travel_minutes(user: User, r: Restaurant) -> int:
    return math.ceil(distance_km(user.lat, user.lng, r.lat, r.lng) / config.TRAVEL_KMPH * 60)


def is_open(r: Restaurant, at: datetime | None = None) -> bool:
    if not r.is_open:
        return False
    if not config.ENFORCE_OPEN_HOURS:
        return True
    t = (at or datetime.now(IST)).strftime("%H:%M")
    start, end = r.open_hours.split("-")
    return start <= t < end if start <= end else (t >= start or t < end)


def _user(s, user_id: int) -> User:
    user = s.get(User, user_id)
    if not user:
        raise CommerceError("NO_USER", "Unknown user.")
    return user


def _cart(s, user_id: int) -> Cart:
    cart = s.get(Cart, user_id)
    if not cart:
        cart = Cart(user_id=user_id, extra_allergens=[])
        s.add(cart)
        s.flush()
    return cart


def _rules(user: User, cart: Cart | None = None, diet=None, exclude_allergens=None):
    """Effective diet and allergens: profile plus anything stricter for this order."""
    try:
        requested = guardrails.normalise_diet(diet) if diet else None
    except ValueError as e:
        raise CommerceError("BAD_DIET", str(e))
    final_diet = guardrails.strictest_diet(user.diet, cart.diet_override if cart else None, requested)
    allergens = guardrails.normalise_allergens(
        list(user.allergens) + list(cart.extra_allergens if cart else []) + list(exclude_allergens or []))
    return final_diet, allergens


def _dish_out(d: Dish, travel: int, diet: str, allergens) -> DishOut:
    reasons = guardrails.violations(d, diet, allergens)
    return DishOut(
        id=d.id, name=guardrails.safe_text(d.name, f"Dish {d.id}", 100), price=d.price, veg_type=d.veg_type,
        jain_friendly=d.jain_friendly, spice_level=d.spice_level, allergens=d.allergens, rating=d.rating,
        prep_minutes=d.prep_minutes, eta_minutes=d.prep_minutes + travel, allowed=not reasons, blocked_reasons=reasons)


def _restaurant_out(user: User, r: Restaurant, eta: int, dishes=()) -> RestaurantOut:
    return RestaurantOut(
        id=r.id, name=guardrails.safe_text(r.name, f"Restaurant {r.id}", 80), cuisine=r.cuisine, rating=r.rating,
        price_band=r.price_band, is_open=is_open(r), distance_km=round(distance_km(user.lat, user.lng, r.lat, r.lng), 1),
        eta_minutes=eta, matching_dishes=list(dishes))


def _matches(query: str, text: str) -> bool:
    words = [w.rstrip("s") if len(w) > 3 else w for w in re.findall(r"[a-z0-9]+", query.lower())]
    return all(re.search(rf"\b{re.escape(w)}", text.lower()) for w in words)


CUISINES = ("South Indian", "North Indian", "Chinese", "Biryani", "Desserts", "Street Food", "Healthy", "Seafood")


def _interpret(query, cuisine, diet):
    """Models often put a whole request in `query`, which matches dish names. Turn the
    descriptive words into filters (diet, cuisine) or drop them, so they can't empty the results."""
    cuisine = next((c for c in CUISINES if c.lower() == (cuisine or "").strip().lower()), None)
    q = (query or "").lower()
    wanted = [diet]
    if re.search(r"\bjain\b", q):
        wanted.append("jain")
    if re.search(r"\bvegetarian\b", q):
        wanted.append("veg")
    # Allergy wording is a restriction, never a dish name ("peanut chikki" is left alone).
    q = re.sub(r"\b(no|without)\s+\w+|\b\w+[\s-]free\b", " ", q)
    q = re.sub(r"\b(jain|vegetarian|food|meal|lunch|dinner|breakfast|something|dish(es)?|light|options?)\b", " ", q)
    for c in ("South Indian", "North Indian", "Chinese", "Street Food", "Seafood"):
        if re.search(rf"\b{c.lower()}\b", q):
            cuisine, q = cuisine or c, re.sub(rf"\b{c.lower()}\b", " ", q)
    q = " ".join(q.split())
    if q == "veg":
        wanted.append("veg")
        q = ""
    wanted = [d for d in wanted if d]
    return q or None, cuisine, (guardrails.strictest_diet(*map(guardrails.normalise_diet, wanted)) if wanted else None)


def search(user_id: int, *, query=None, cuisine=None, veg_only=False, min_price=None, max_price=None, min_rating=None,
           max_eta_minutes=None, min_spice=None, max_spice=None, exclude_allergens=None, diet=None,
           restaurant_id=None, include_closed=False, sort="relevance", limit=10, dishes_per_restaurant=5) -> SearchOut:
    try:
        query, cuisine, diet = _interpret(query, cuisine, diet)
    except ValueError as e:
        raise CommerceError("BAD_DIET", str(e))
    with Session() as s:
        user = _user(s, user_id)
        eff_diet, allergens = _rules(user, s.get(Cart, user_id), "veg" if veg_only and not diet else diet, exclude_allergens)
        stmt = select(Restaurant).where(Restaurant.city == user.city)
        if cuisine:
            stmt = stmt.where(Restaurant.cuisine.ilike(cuisine.strip()))
        if min_rating is not None:
            stmt = stmt.where(Restaurant.rating >= min_rating)
        if restaurant_id:
            stmt = stmt.where(Restaurant.id == restaurant_id)
        restaurants = {r.id: r for r in s.scalars(stmt) if include_closed or is_open(r)}
        dishes = s.scalars(select(Dish).where(Dish.restaurant_id.in_(restaurants)).order_by(Dish.id)).all()

    found: dict[str, list[DishOut]] = {}
    excluded, reasons = 0, set()
    for d in dishes:
        r = restaurants[d.restaurant_id]
        if query and not (_matches(query, d.name) or _matches(query, r.name)):
            continue
        if (min_price is not None and d.price < min_price) or (max_price is not None and d.price > max_price):
            continue
        if (min_spice is not None and d.spice_level < min_spice) or (max_spice is not None and d.spice_level > max_spice):
            continue
        out = _dish_out(d, travel_minutes(user, r), eff_diet, allergens)
        if max_eta_minutes is not None and out.eta_minutes > max_eta_minutes:
            continue
        if not out.allowed:
            excluded += 1
            reasons.update(out.blocked_reasons)
            continue
        found.setdefault(r.id, []).append(out)

    keys = {
        "relevance": lambda d: (-d.rating, d.eta_minutes, d.price),
        "rating": lambda d: (-d.rating, d.price),
        "price": lambda d: (d.price, -d.rating),
        "eta": lambda d: (d.eta_minutes, -d.rating),
    }
    key = keys.get(sort, keys["relevance"])
    results = []
    for rid, items in found.items():
        items.sort(key=key)
        results.append(_restaurant_out(user, restaurants[rid], min(i.eta_minutes for i in items), items[:dishes_per_restaurant]))
    if sort == "price":
        results.sort(key=lambda r: (r.matching_dishes[0].price, -r.rating))
    elif sort == "eta":
        results.sort(key=lambda r: (r.eta_minutes, -r.rating))
    elif sort == "rating":
        results.sort(key=lambda r: (-r.rating, r.eta_minutes))
    else:
        results.sort(key=lambda r: -(r.matching_dishes[0].rating + r.rating - r.eta_minutes / 60))
    return SearchOut(city=user.city, restaurants=results[: max(1, min(limit, 30))],
                     excluded_for_safety=excluded, excluded_reasons=sorted(reasons))


def menu(user_id: int, restaurant_id: str) -> MenuOut:
    with Session() as s:
        user = _user(s, user_id)
        r = s.get(Restaurant, restaurant_id)
        if not r:
            raise CommerceError("NOT_FOUND", f"No restaurant {restaurant_id}.")
        diet, allergens = _rules(user, s.get(Cart, user_id))
        travel = travel_minutes(user, r)
        dishes = [_dish_out(d, travel, diet, allergens)
                  for d in s.scalars(select(Dish).where(Dish.restaurant_id == r.id).order_by(Dish.id))]
        return MenuOut(restaurant=_restaurant_out(user, r, travel + min((d.prep_minutes for d in dishes), default=0)), dishes=dishes)


def _cart_view(s, user: User) -> CartOut:
    cart = s.get(Cart, user.id)
    diet, allergens = _rules(user, cart)
    rows = s.execute(select(CartItem, Dish).join(Dish, Dish.id == CartItem.dish_id)
                     .where(CartItem.user_id == user.id).order_by(CartItem.id)).all()
    if not rows:
        return CartOut(diet_applied=diet, allergens_applied=allergens)
    r = s.get(Restaurant, cart.restaurant_id)
    lines = [LineOut(dish_id=d.id, name=guardrails.safe_text(d.name, f"Dish {d.id}", 100), quantity=i.quantity,
                     unit_price=d.price, line_total=d.price * i.quantity, allergens=d.allergens,
                     spice_level=d.spice_level, veg_type=d.veg_type) for i, d in rows]
    return CartOut(restaurant_id=r.id, restaurant_name=guardrails.safe_text(r.name, f"Restaurant {r.id}", 80), items=lines,
                   total=sum(x.line_total for x in lines), eta_minutes=max(d.prep_minutes for _, d in rows) + travel_minutes(user, r),
                   diet_applied=diet, allergens_applied=allergens)


def view_cart(user_id: int) -> CartOut:
    with Session() as s:
        return _cart_view(s, _user(s, user_id))


def clear_cart(user_id: int) -> CartOut:
    with Session() as s:
        user = _user(s, user_id)
        _empty(s, user_id)
        s.commit()
        return _cart_view(s, user)


def _empty(s, user_id: int) -> None:
    s.execute(delete(CartItem).where(CartItem.user_id == user_id))
    cart = _cart(s, user_id)
    cart.restaurant_id, cart.extra_allergens, cart.diet_override = None, [], None
    s.flush()


def _deliverable(user: User, r: Restaurant) -> None:
    if r.city != user.city:
        raise CommerceError("OUT_OF_AREA", f"{r.name} is in {r.city}; your address is in {user.city}.")
    if not is_open(r):
        raise CommerceError("RESTAURANT_CLOSED", f"{r.name} is closed and cannot take orders.")


def add_to_cart(user_id: int, dish_id: str, quantity: int = 1, *, replace_cart=False, exclude_allergens=None, diet=None) -> CartOut:
    if not 1 <= quantity <= 50:
        raise CommerceError("BAD_QUANTITY", "Quantity must be between 1 and 50.")
    with Session() as s:
        user = _user(s, user_id)
        dish = s.get(Dish, dish_id)
        if not dish:
            raise CommerceError("NOT_FOUND", f"No dish {dish_id}.")
        r = s.get(Restaurant, dish.restaurant_id)
        _deliverable(user, r)
        if replace_cart:
            _empty(s, user_id)
        cart = _cart(s, user_id)
        eff_diet, allergens = _rules(user, cart, diet, exclude_allergens)
        blocked = guardrails.violations(dish, eff_diet, allergens)
        if blocked:
            raise CommerceError("UNSAFE_DISH", f"{dish.name} was not added: {', '.join(blocked)}.")
        existing = s.scalars(select(CartItem).where(CartItem.user_id == user_id)).all()
        if existing and cart.restaurant_id != r.id:
            raise CommerceError("OTHER_RESTAURANT", "The cart holds items from another restaurant. Pass replace_cart=true to start again.")
        # A newly stated restriction must also hold for what is already in the cart.
        for item in existing:
            other = s.get(Dish, item.dish_id)
            if guardrails.violations(other, eff_diet, allergens):
                raise CommerceError("CART_CONFLICT", f"{other.name} in your cart breaks the new restriction. Remove it first.")
        cart.restaurant_id = r.id
        cart.extra_allergens = guardrails.normalise_allergens(list(cart.extra_allergens) + list(exclude_allergens or []))
        cart.diet_override = guardrails.strictest_diet(cart.diet_override, guardrails.normalise_diet(diet)) if diet else cart.diet_override
        line = next((i for i in existing if i.dish_id == dish_id), None)
        if line:
            if line.quantity + quantity > 50:
                raise CommerceError("BAD_QUANTITY", "At most 50 of one dish.")
            line.quantity += quantity
        else:
            s.add(CartItem(user_id=user_id, dish_id=dish_id, quantity=quantity))
        s.commit()
        return _cart_view(s, user)


def update_cart_item(user_id: int, dish_id: str, quantity: int) -> CartOut:
    if not 0 <= quantity <= 50:
        raise CommerceError("BAD_QUANTITY", "Quantity must be between 0 and 50.")
    with Session() as s:
        user = _user(s, user_id)
        line = s.scalar(select(CartItem).where(CartItem.user_id == user_id, CartItem.dish_id == dish_id))
        if not line:
            raise CommerceError("NOT_IN_CART", f"{dish_id} is not in your cart.")
        if quantity:
            line.quantity = quantity
        else:
            s.delete(line)
            s.flush()
            if not s.scalar(select(CartItem.id).where(CartItem.user_id == user_id).limit(1)):
                _cart(s, user_id).restaurant_id = None
        s.commit()
        return _cart_view(s, user)


def _cart_hash(user: User, cart: CartOut) -> str:
    body = [user.address, user.lat, user.lng, cart.restaurant_id, cart.total,
            [(i.dish_id, i.quantity, i.unit_price) for i in cart.items]]
    return hashlib.sha256(json.dumps(body).encode()).hexdigest()


def _check_orderable(s, user: User) -> CartOut:
    cart = _cart_view(s, user)
    if not cart.items:
        raise CommerceError("EMPTY_CART", "Your cart is empty.")
    _deliverable(user, s.get(Restaurant, cart.restaurant_id))
    for line in cart.items:
        blocked = guardrails.violations(s.get(Dish, line.dish_id), cart.diet_applied, cart.allergens_applied)
        if blocked:
            raise CommerceError("UNSAFE_DISH", f"{line.name}: {', '.join(blocked)}. Remove it first.")
    return cart


def preview_order(user_id: int, *, max_total=None, max_eta_minutes=None) -> PreviewOut:
    with Session() as s:
        user = _user(s, user_id)
        cart = _check_orderable(s, user)
        if max_total is not None and cart.total > max_total:
            raise CommerceError("OVER_BUDGET", f"Cart total ₹{cart.total} is above the ₹{max_total} limit for this order.")
        if max_eta_minutes is not None and cart.eta_minutes > max_eta_minutes:
            raise CommerceError("TOO_SLOW", f"Delivery takes about {cart.eta_minutes} min, over the {max_eta_minutes} min limit.")
        # Only the newest preview can be used to order.
        s.execute(delete(Confirmation).where(Confirmation.user_id == user_id, Confirmation.used_at.is_(None)))
        conf = Confirmation(id="cnf_" + secrets.token_urlsafe(18), user_id=user_id, cart_hash=_cart_hash(user, cart),
                            total=cart.total, expires_at=now() + config.CONFIRMATION_TTL)
        s.add(conf)
        s.commit()
        large = cart.total > config.LARGE_ORDER_LIMIT
        over = cart.total > user.budget
        message = "Show this preview to the user and call place_order only after they explicitly agree."
        if large:
            message = (f"Total ₹{cart.total} is above ₹{config.LARGE_ORDER_LIMIT}. Ask the user a second time about this amount, "
                       "then call place_order with confirm_large_order=true.")
        elif over:
            message += f" Note: this is above their usual ₹{user.budget} budget."
        return PreviewOut(confirmation_id=conf.id, expires_in_seconds=config.CONFIRMATION_TTL, cart=cart,
                          delivery_address=user.address, over_budget=over, requires_large_order_confirmation=large, message=message)


def place_order(user_id: int, confirmation_id: str, *, confirm_large_order=False) -> OrderOut:
    with Session() as s:
        user = _user(s, user_id)
        conf = s.get(Confirmation, confirmation_id or "")
        if not conf or conf.user_id != user_id:
            raise CommerceError("INVALID_CONFIRMATION", "Unknown confirmation id. Call preview_order first.")
        if conf.used_at is not None:
            raise CommerceError("INVALID_CONFIRMATION", "This confirmation id was already used.")
        if conf.expires_at < now():
            raise CommerceError("CONFIRMATION_EXPIRED", "The preview expired. Call preview_order again.")
        cart = _check_orderable(s, user)
        if _cart_hash(user, cart) != conf.cart_hash:
            raise CommerceError("CART_CHANGED", "Cart or address changed after the preview. Call preview_order again.")
        if cart.total > config.LARGE_ORDER_LIMIT and confirm_large_order is not True:
            raise CommerceError("LARGE_ORDER_CONFIRMATION_REQUIRED",
                                f"₹{cart.total} is above ₹{config.LARGE_ORDER_LIMIT}. Ask the user again, then pass confirm_large_order=true.")
        # Atomic single use: two concurrent calls cannot both win.
        claimed = s.execute(update(Confirmation).where(Confirmation.id == conf.id, Confirmation.used_at.is_(None))
                            .values(used_at=now()))
        if claimed.rowcount != 1:
            raise CommerceError("INVALID_CONFIRMATION", "This confirmation id was already used.")
        order = Order(id="ORD-" + secrets.token_hex(5).upper(), user_id=user_id, restaurant_id=cart.restaurant_id,
                      confirmation_id=conf.id, items=[x.model_dump() for x in cart.items], total=cart.total,
                      address=user.address, status="PLACED", eta_minutes=cart.eta_minutes)
        s.add(order)
        _empty(s, user_id)
        try:
            s.commit()
        except IntegrityError:
            raise CommerceError("INVALID_CONFIRMATION", "This confirmation id was already used.")
        return _order_out(s, order)


def _advance(order: Order) -> bool:
    """Order-status simulator: one step every SIM_STEP_SECONDS. Returns True on change."""
    if order.status in ("DELIVERED", "CANCELLED"):
        return False
    step = int((now() - order.created_at) / max(config.SIM_STEP_SECONDS, 0.01))
    target = STATUSES[max(STATUSES.index(order.status), min(step, len(STATUSES) - 1))]
    changed = target != order.status
    order.status = target
    return changed


def advance_all() -> None:
    with Session() as s:
        for order in s.scalars(select(Order).where(Order.status.not_in(["DELIVERED", "CANCELLED"]))):
            _advance(order)
        s.commit()


def _order_out(s, o: Order) -> OrderOut:
    r = s.get(Restaurant, o.restaurant_id)
    done = o.status in ("DELIVERED", "CANCELLED")
    return OrderOut(order_id=o.id, status=o.status, restaurant_name=guardrails.safe_text(r.name, r.id, 80),
                    items=[LineOut(**i) for i in o.items], total=o.total, delivery_address=o.address, eta_minutes=o.eta_minutes,
                    minutes_remaining=0 if done else max(0, o.eta_minutes - int((now() - o.created_at) / 60)),
                    can_cancel=o.status in CANCELLABLE)


def _own_order(s, user_id: int, order_id: str | None) -> Order:
    stmt = select(Order).where(Order.user_id == user_id)
    stmt = stmt.where(Order.id == order_id) if order_id else stmt.order_by(Order.created_at.desc())
    order = s.scalars(stmt.limit(1)).first()
    if not order:
        raise CommerceError("NOT_FOUND", "No such order.")
    return order


def track_order(user_id: int, order_id: str | None = None) -> OrderOut:
    with Session() as s:
        order = _own_order(s, user_id, order_id)
        if _advance(order):
            s.commit()
        return _order_out(s, order)


def list_orders(user_id: int, limit: int = 10) -> list[OrderOut]:
    with Session() as s:
        orders = s.scalars(select(Order).where(Order.user_id == user_id).order_by(Order.created_at.desc()).limit(limit)).all()
        for o in orders:
            _advance(o)
        s.commit()
        return [_order_out(s, o) for o in orders]


def cancel_order(user_id: int, order_id: str) -> OrderOut:
    with Session() as s:
        order = _own_order(s, user_id, order_id)
        _advance(order)
        if order.status not in CANCELLABLE:
            s.commit()
            raise CommerceError("CANNOT_CANCEL", f"Order is {order.status}; it can only be cancelled before preparation starts.")
        order.status = "CANCELLED"
        s.commit()
        return _order_out(s, order)


def usual(user_id: int) -> UsualOut:
    """Preference memory: the dish this user has ordered most often."""
    with Session() as s:
        counts: dict[str, int] = {}
        for o in s.scalars(select(Order).where(Order.user_id == user_id, Order.status != "CANCELLED")):
            for line in o.items:
                counts[line["dish_id"]] = counts.get(line["dish_id"], 0) + 1
        if not counts:
            return UsualOut()
        dish = s.get(Dish, max(counts, key=counts.get))
        r = s.get(Restaurant, dish.restaurant_id)
        return UsualOut(dish_id=dish.id, name=dish.name, restaurant_id=r.id, restaurant_name=r.name, times_ordered=counts[dish.id])


def city_centres() -> dict[str, tuple[float, float]]:
    with Session() as s:
        acc: dict[str, list] = {}
        for r in s.scalars(select(Restaurant)):
            acc.setdefault(r.city, []).append((r.lat, r.lng))
    return {c: (sum(a for a, _ in v) / len(v), sum(b for _, b in v) / len(v)) for c, v in acc.items()}
