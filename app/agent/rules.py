"""Offline planner: handles ordering without any LLM, so the app and the evals run
with no API key. It calls the same MCP tools as the LLM planner."""
import re

from . import parse

DISHES = [
    "hyderabadi chicken biryani", "chicken biryani", "mutton biryani", "paneer biryani", "veg dum biryani", "veg biryani",
    "egg biryani", "biryani", "egg fried rice", "schezwan fried rice", "fried rice", "lemon rice", "jeera rice",
    "mysore masala dosa", "masala dosa", "dosa", "idli", "medu vada", "vada pav", "vada", "rava upma", "upma",
    "paneer butter masala", "kadai paneer", "chilli paneer", "paneer tikka", "paneer", "dal makhani", "dal",
    "chole bhature", "aloo paratha", "paratha", "pav bhaji", "pani puri", "bhel puri", "dabeli", "sprouts chaat", "chaat",
    "hakka noodles", "noodles", "manchurian", "kung pao chicken", "butter chicken", "chettinad chicken", "rogan josh",
    "chicken kathi roll", "kathi roll", "roll", "grilled chicken bowl", "quinoa salad", "salad", "millet khichdi", "khichdi",
    "veg thali", "thali", "prawn curry", "prawn", "crab masala", "crab", "fish fry", "fish", "mutton", "chicken", "curry",
    "gulab jamun", "rasmalai", "fruit custard", "custard", "chocolate brownie", "brownie", "peanut chikki", "chikki",
]
CUISINES = {"south indian": "South Indian", "north indian": "North Indian", "chinese": "Chinese", "seafood": "Seafood",
            "street food": "Street Food", "healthy": "Healthy", "dessert": "Desserts", "desserts": "Desserts",
            "sweet": "Desserts", "meetha": "Desserts"}
SWEETS = ("gulab jamun", "rasmalai", "custard", "brownie", "chikki")
SIDES = ("jeera rice",)
# Closest substitutes to try first when the requested dish can't be served.
SIMILAR = {
    "prawn curry": ["fish fry", "chettinad chicken", "rogan josh"], "prawn": ["fish fry", "chicken"],
    "crab masala": ["fish fry", "chettinad chicken"], "crab": ["fish fry", "chicken"],
    "egg fried rice": ["schezwan fried rice", "lemon rice", "jeera rice"], "egg biryani": ["veg dum biryani", "biryani"],
    "paneer biryani": ["veg dum biryani", "paneer"], "chicken biryani": ["biryani", "chicken"],
}


def _dish_term(text: str) -> str | None:
    t = re.sub(r"\b(no|without|bina|allergic to|allergy to)\s+[a-z_]+", " ", text.lower())
    t = re.sub(r"\b[a-z_]+[\s-]free\b", " ", t)
    for d in DISHES:
        if re.search(rf"\b{d}(s|es)?\b", t):
            return d
    return None


def _cuisine(text: str) -> str | None:
    t = text.lower()
    return next((v for k, v in CUISINES.items() if re.search(rf"\b{k}\b", t)), None)


def _sweet(name: str) -> bool:
    return any(x in name.lower() for x in SWEETS)


def _options(results: dict, n: int = 3) -> list[dict]:
    out, seen = [], set()
    for r in results.get("restaurants", []):
        for d in r["matching_dishes"]:
            base = re.sub(r"\s*\(.*?\)", "", d["name"])
            if base in seen:
                continue
            seen.add(base)
            out.append({"dish_id": d["id"], "name": d["name"], "price": d["price"], "restaurant": r["name"], "eta": d["eta_minutes"]})
            break
        if len(out) == n:
            break
    return out


class RulesPlanner:
    def __init__(self, turn):
        self.turn = turn  # app.agent.genie.Turn

    async def run(self, text: str) -> str:
        t, state = text.lower().strip(), self.turn.state

        choice = state.pop("choices", None)
        if choice:
            m = re.match(r"^\s*(?:option\s*|number\s*)?([1-3])\b|^\s*(?:the\s+)?(first|second|third)\b", t)
            index = (int(m.group(1)) - 1 if m.group(1) else ["first", "second", "third"].index(m.group(2))) if m else None
            if index is None and parse.YES.match(t):
                index = 0
            if index is None:
                index = next((i for i, o in enumerate(choice["options"]) if re.sub(r"\s*\(.*?\)", "", o["name"]).lower() in t), None)
            if index is not None and index < len(choice["options"]):
                return await self._add(choice["options"][index]["dish_id"], choice["quantity"], replace=True)
            if parse.NO.match(t):
                return "Okay, I haven't added anything. What would you like instead?"

        # "budget 600" only changes the limit; the cart stays.
        if re.match(r"^\s*(ok(ay)?[, ]+)?(new |my )?(budget|limit)( is| of| to)?\s*(₹|rs\.?)?\s*\d{2,5}\s*$", t):
            if (await self._cart())["items"]:
                self.turn.cart_changed = True
                return f"Budget for this order set to ₹{state['constraints']['max_total']}."
            if state.get("last_request"):
                return await self._order(state["last_request"])
            return "Noted. What would you like to eat?"
        if re.search(r"\bcancel\b", t):
            return await self._cancel(text)
        if re.search(r"\b(track|where('s| is) my|order status|status of|kahan|kab (tak )?aayega)\b", t):
            r = await self.turn.call("track_order", {})
            if not r.ok:
                return "You have no orders yet."
            d = r.data
            return f"Order {d['order_id']} from {d['restaurant_name']} is {d['status'].replace('_', ' ').lower()}; about {d['minutes_remaining']} min left."
        if re.search(r"\b(show|view|what'?s in)\b.*\bcart\b|^cart$", t):
            r = await self.turn.call("view_cart", {})
            if not r.data["items"]:
                return "Your cart is empty."
            return "In your cart: " + ", ".join(f"{i['quantity']} × {i['name']}" for i in r.data["items"]) + f" (₹{r.data['total']})."
        if re.search(r"\b(usual|same as last|last time|wahi|phir se)\b", t):
            r = await self.turn.call("get_usual", {})
            if not r.data.get("dish_id"):
                return "I don't know your usual yet, since you have no past orders. What would you like?"
            return await self._add(r.data["dish_id"], parse.quantity_in(text) or 1, replace=True,
                                   lead=f"Your usual from {r.data['restaurant_name']}: {r.data['name']}. ")
        if re.search(r"\b(make (it|that)|change (it|the quantity) to|one more|ek aur|add another)\b|\bkar do\b.*\b(do|two|teen|\d)\b|^(do|two|teen|\d+) kar do", t):
            return await self._quantity(text)
        if re.search(r"\b(swap|replace|instead of|change the|badal)\b", t):
            return await self._swap(text)
        if re.search(r"^\s*(remove|delete|drop|hata)\b|\bhata do\b", t):
            return await self._remove(text)

        # Answer to an earlier clarifying question: read both messages together.
        earlier = state.pop("clarify", None)
        if earlier:
            text = f"{earlier}. {text}"
        return await self._order(text)

    async def _cart(self) -> dict:
        return (await self.turn.call("view_cart", {})).data

    async def _quantity(self, text: str) -> str:
        cart = await self._cart()
        if not cart["items"]:
            return "Your cart is empty. Which dish would you like two of?"
        t = text.lower()
        target = next((i for i in cart["items"] if re.sub(r"\s*\(.*?\)", "", i["name"]).lower() in t), cart["items"][-1])
        if re.search(r"one more|ek aur|another", t):
            qty = target["quantity"] + 1
        else:
            qty = parse.quantity_in(text) or (2 if re.search(r"\bdo\b.*kar|kar do", t) else None)
        if not qty:
            return "How many would you like?"
        r = await self.turn.call("update_cart_item", {"dish_id": target["dish_id"], "quantity": qty})
        return f"Updated to {qty} × {target['name']}." if r.ok else r.error

    async def _remove(self, text: str) -> str:
        cart = await self._cart()
        words = set(re.findall(r"[a-z]{3,}", text.lower())) - {"remove", "delete", "drop", "the", "from", "cart", "hata"}
        target = next((i for i in cart["items"] if words & set(re.findall(r"[a-z]{3,}", i["name"].lower()))), None)
        if not target:
            return "Which item should I remove?" if cart["items"] else "Your cart is already empty."
        r = await self.turn.call("update_cart_item", {"dish_id": target["dish_id"], "quantity": 0})
        return f"Removed {target['name']}." if r.ok else r.error

    async def _swap(self, text: str) -> str:
        cart = await self._cart()
        if not cart["items"]:
            return "There is nothing in your cart to swap. What would you like to order?"
        first = re.split(r"\b(?:for|with|to)\b", text.lower())[0]
        words = set(re.findall(r"[a-z]{3,}", first)) - {"swap", "replace", "the", "change", "instead"}
        old = next((i for i in cart["items"] if words & set(re.findall(r"[a-z]{3,}", i["name"].lower()))), cart["items"][-1])
        rest = text.lower()[len(first):]
        args = {"diet": self.turn.state["constraints"].get("diet"), "limit": 1}
        args["query"] = None
        menu = await self.turn.call("get_menu", {"restaurant_id": cart["restaurant_id"]})
        banned = set(self.turn.state["constraints"].get("allergens", []))
        options = [d for d in menu.data["dishes"] if d["allowed"] and not banned & set(d["allergens"])
                   and d["id"] != old["dish_id"] and _sweet(d["name"]) == _sweet(old["name"])]
        if re.search(r"less spicy|mild|kam (teekha|spicy)|not (too )?spicy", text.lower()):
            options = [d for d in options if d["spice_level"] < old["spice_level"]]
        elif re.search(r"more spicy|spicier|zyada", text.lower()):
            options = [d for d in options if d["spice_level"] > old["spice_level"]]
        if re.search(r"cheaper|sasta", text.lower()):
            options = [d for d in options if d["price"] < old["unit_price"]]
        wanted = _dish_term(rest)
        if wanted:
            options = [d for d in options if wanted in d["name"].lower()]
        if not options:
            return f"{cart['restaurant_name']} has nothing that fits as a swap for {old['name']}. Your cart is unchanged."
        base = lambda name: re.sub(r"\s*\((Regular|Large|Combo|Special)\)", "", name)
        options = [d for d in options if base(d["name"]) != base(old["name"])] or options
        stem = set(re.findall(r"[a-z]{4,}", old["name"].lower()))
        options.sort(key=lambda d: (not stem & set(re.findall(r"[a-z]{4,}", d["name"].lower())),
                                    d["veg_type"] != old["veg_type"], -d["rating"], d["price"]))
        new = options[0]
        added = await self.turn.call("add_to_cart", {"dish_id": new["id"], "quantity": old["quantity"]})
        if not added.ok:
            return added.error
        await self.turn.call("update_cart_item", {"dish_id": old["dish_id"], "quantity": 0})
        return f"Swapped {old['name']} for {new['name']} (spice {new['spice_level']}/5)."

    async def _cancel(self, text: str) -> str:
        m = re.search(r"ord-[0-9a-f]+", text, re.I)
        args = {"order_id": m.group(0).upper()} if m else {}
        current = await self.turn.call("track_order", args)
        if not current.ok:
            return "You have no order to cancel."
        r = await self.turn.call("cancel_order", {"order_id": current.data["order_id"]})
        return f"Cancelled order {r.data['order_id']}." if r.ok else r.error

    async def _add(self, dish_id: str, quantity: int, *, replace: bool, lead: str = "") -> str:
        r = await self.turn.call("add_to_cart", {"dish_id": dish_id, "quantity": quantity, "replace_cart": replace})
        if not r.ok:
            return r.error
        return lead + "Added " + ", ".join(f"{i['quantity']} × {i['name']}" for i in r.data["items"]) + f" from {r.data['restaurant_name']}."

    async def _offer(self, lead: str, options: list[dict], quantity: int) -> str:
        self.turn.state["choices"] = {"options": options, "quantity": quantity}
        lines = [f"{i}. {o['name']}, ₹{o['price']} from {o['restaurant']} (about {o['eta']} min)" for i, o in enumerate(options, 1)]
        return lead + "\n" + "\n".join(lines) + "\nWhich one should I add? (1, 2, 3 or no)"

    async def _order(self, text: str) -> str:
        t = text.lower()
        c = self.turn.state["constraints"]
        term, cuisine = _dish_term(text), _cuisine(text)
        self.turn.state["last_request"] = re.sub(r"\b(under|below|within budget of)\s*(₹|rs\.?)?\s*\d{2,5}\b(?!\s*min)", "", t)
        named = re.search(r"\bfrom\s+([a-z]+(?:\s+[a-z]+)?\s+\d{1,3})\b", t)
        restaurant = named.group(1) if named else None
        light = bool(re.search(r"\b(light|halka)\b", t))
        meal = re.search(r"\b(breakfast|lunch|dinner|snack|nashta)\b", t)
        specific = any([term, cuisine, restaurant, light, meal, parse.constraints(text),
                        re.search(r"\b(jain|veg)\b", t)])
        if not specific:
            self.turn.state["clarify"] = text
            return "Happy to help. What are you in the mood for: a particular dish or cuisine, and is there a budget?"
        if term == "veg biryani":
            term = "veg dum biryani"

        qty = parse.quantity_in(text) or 1
        args: dict = {"limit": 30}
        if restaurant:
            args["query"] = restaurant
        elif term:
            args["query"] = term
        if cuisine and not term:
            args["cuisine"] = cuisine
        for key in ("min_spice", "max_spice"):
            if key in c:
                args[key] = c[key]
        if light:
            args.update(max_spice=2, sort="price")
        explicit = c.get("max_total")
        limit = explicit or (self.turn.budget if qty <= 2 else None)
        if limit:
            args["max_price"] = limit // qty
        if "max_eta" in c:
            args["max_eta_minutes"] = c["max_eta"]

        async def find(a: dict) -> dict:
            res = (await self.turn.call("search_restaurants", a)).data
            if not (term and _sweet(term)) and cuisine != "Desserts" and not restaurant:
                for r in res["restaurants"]:
                    r["matching_dishes"] = [d for d in r["matching_dishes"] if not _sweet(d["name"]) and d["name"].split(" (")[0].lower() not in SIDES]
                res["restaurants"] = [r for r in res["restaurants"] if r["matching_dishes"]]
            return res

        res = await find(args)
        note = ""
        if not res["restaurants"] and "min_spice" in args and args["min_spice"] > 3:
            args["min_spice"] = 3
            res = await find(args)
        if not res["restaurants"] and limit and not explicit:
            args.pop("max_price")
            res = await find(args)
            note = f"Nothing matched within your usual ₹{self.turn.budget}, so this goes above it. "

        options = _options(res)
        if options:
            # "chicken biryani for two" -> act; the preview still needs a yes.
            added = await self._add(options[0]["dish_id"], qty, replace=not re.search(r"\b(also|add|aur|bhi)\b", t), lead=note)
            return added

        # Nothing fits. Say why, and never relax allergens or diet.
        why = ""
        if res["excluded_for_safety"]:
            why = f" Matching dishes were left out ({', '.join(res['excluded_reasons'])})."
        what = term or cuisine or restaurant or "that"
        limits = []
        if explicit:
            limits.append(f"under ₹{explicit}")
        if "max_eta" in c:
            limits.append(f"within {c['max_eta']} min")
        suitable = " that is safe for you" if why else ""
        lead = f"I couldn't find {what}{' ' + ' and '.join(limits) if limits else ''}{suitable} from an open restaurant in your city.{why}"
        if restaurant:
            lead = f"I couldn't find anything safe from a restaurant called {restaurant.title()} that is open in your city.{why}"
        if explicit and (cuisine == "Desserts" or (term and _sweet(term))):
            # Offering a savoury dish for a dessert helps nobody; say what it would cost instead.
            relaxed = {k: v for k, v in args.items() if k != "max_price"}
            cheapest = _options(await find({**relaxed, "sort": "price"}), 1)
            if cheapest:
                return (f"{lead} The cheapest safe option is {cheapest[0]['name']} at ₹{cheapest[0]['price']}. "
                        f"Reply \"budget {cheapest[0]['price'] * qty}\" if that works.")
        alt = {k: v for k, v in args.items() if k in ("max_price", "max_eta_minutes", "limit")}
        fallback, seen = [], set()
        for similar in SIMILAR.get(term, []):
            for option in _options(await find({**alt, "query": similar}), 1):
                if option["dish_id"] not in seen:
                    seen.add(option["dish_id"])
                    fallback.append(option)
            if len(fallback) == 3:
                break
        fallback = fallback or _options(await find(alt))
        if fallback:
            return await self._offer(lead + " Here are some alternatives:", fallback, qty)
        return lead + " Would you like to change the budget or time limit?"
