"""REST API: auth, profile, commerce, chat streaming and live order events."""
import asyncio
import json
import re
import secrets
import time
from collections import defaultdict
from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from . import commerce, guardrails, security
from .db import ChatState, Session, User

router = APIRouter(prefix="/api")
_hits: dict[str, list[float]] = defaultdict(list)


def rate_limit(request: Request, bucket: str, per_minute: int) -> None:
    key = f"{bucket}:{request.client.host if request.client else '?'}"
    recent = [t for t in _hits[key] if t > time.time() - 60]
    if len(recent) >= per_minute:
        raise HTTPException(429, "Too many requests. Try again in a minute.")
    _hits[key] = recent + [time.time()]


def bearer(authorization: str = Header(default="")) -> str:
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Missing bearer token.")
    return token


def current_user(token: str = Depends(bearer)) -> User:
    user = security.user_for_token(token)
    if not user:
        raise HTTPException(401, "Invalid or expired token.")
    return user


class ProfileIn(BaseModel):
    name: str = Field("", max_length=100)
    city: str = "Bengaluru"
    address: str = Field("", max_length=300)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    diet: str = "nonveg"
    allergens: list[str] = Field(default_factory=list, max_length=20)
    budget: int = Field(500, ge=50, le=100000)


class SignupIn(ProfileIn):
    email: str = Field(max_length=200)
    password: str = Field(min_length=8, max_length=200)


class LoginIn(BaseModel):
    email: str
    password: str = Field(max_length=200)


def _profile_fields(data: ProfileIn) -> dict:
    centres = commerce.city_centres()
    city = next((c for c in centres if c.lower() == data.city.strip().lower()), None)
    if not city:
        raise HTTPException(422, f"city must be one of {', '.join(sorted(centres))}")
    try:
        diet = guardrails.normalise_diet(data.diet)
    except ValueError as e:
        raise HTTPException(422, str(e))
    lat, lng = centres[city]
    if data.lat is not None and data.lng is not None:
        if commerce.distance_km(lat, lng, data.lat, data.lng) > 60:
            raise HTTPException(422, f"Those coordinates are not in {city}.")
        lat, lng = data.lat, data.lng
    return {"name": data.name, "city": city, "address": data.address.strip() or f"Home, {city}", "lat": lat, "lng": lng,
            "diet": diet, "allergens": guardrails.normalise_allergens(data.allergens), "budget": data.budget}


def public_profile(u: User) -> dict:
    return {k: getattr(u, k) for k in ("id", "email", "name", "city", "address", "lat", "lng", "diet", "allergens", "budget")}


def _create_user(email: str, password_hash: str, fields: dict) -> User:
    with Session() as s:
        user = User(email=email, password_hash=password_hash, **fields)
        s.add(user)
        try:
            s.commit()
        except IntegrityError:
            raise HTTPException(409, "That email is already registered.")
        return user


@router.post("/auth/signup", status_code=201)
def signup(data: SignupIn, request: Request):
    rate_limit(request, "signup", 20)
    email = data.email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(422, "Enter a valid email address.")
    user = _create_user(email, security.hash_password(data.password), _profile_fields(data))
    return {"token": security.issue_token(user.id), "profile": public_profile(user)}


@router.post("/auth/login")
def login(data: LoginIn, request: Request):
    rate_limit(request, "login", 20)
    with Session() as s:
        user = s.scalar(select(User).where(User.email == data.email.strip().lower()))
    if not user or not security.verify_password(data.password, user.password_hash):
        raise HTTPException(401, "Wrong email or password.")
    return {"token": security.issue_token(user.id), "profile": public_profile(user)}


@router.post("/auth/logout", status_code=204)
def logout(token: str = Depends(bearer)):
    security.revoke_token(token)


@router.post("/eval/token")
def eval_token(data: ProfileIn, request: Request):
    """Required by the brief: a fresh throwaway user with the given profile."""
    rate_limit(request, "eval", 120)
    user = _create_user(f"eval-{secrets.token_hex(10)}@eval.invalid", "!", _profile_fields(data))
    return {"token": security.issue_token(user.id)}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return public_profile(user)


@router.put("/me")
def update_me(data: ProfileIn, user: User = Depends(current_user)):
    fields = _profile_fields(data)
    with Session() as s:
        row = s.get(User, user.id)
        for key, value in fields.items():
            setattr(row, key, value)
        s.commit()
        return public_profile(row)


@router.get("/cities")
def cities():
    return sorted(commerce.city_centres())


@router.get("/restaurants")
def restaurants(q: str | None = None, cuisine: str | None = None, veg: bool = False, min_price: int | None = None,
                max_price: int | None = None, min_rating: float | None = None, max_eta: int | None = None,
                sort: str = "relevance", include_closed: bool = False, limit: int = 20, user: User = Depends(current_user)):
    return commerce.search(user.id, query=q, cuisine=cuisine, veg_only=veg, min_price=min_price, max_price=max_price,
                           min_rating=min_rating, max_eta_minutes=max_eta, sort=sort, include_closed=include_closed, limit=limit)


@router.get("/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, user: User = Depends(current_user)):
    return commerce.menu(user.id, restaurant_id)


class AddIn(BaseModel):
    dish_id: str
    quantity: int = 1
    replace_cart: bool = False


class QuantityIn(BaseModel):
    quantity: int


class PlaceIn(BaseModel):
    confirmation_id: str
    confirm_large_order: bool = False


@router.get("/cart")
def get_cart(user: User = Depends(current_user)):
    return commerce.view_cart(user.id)


@router.post("/cart/items")
def add_item(data: AddIn, user: User = Depends(current_user)):
    return commerce.add_to_cart(user.id, data.dish_id, data.quantity, replace_cart=data.replace_cart)


@router.patch("/cart/items/{dish_id}")
def set_item(dish_id: str, data: QuantityIn, user: User = Depends(current_user)):
    return commerce.update_cart_item(user.id, dish_id, data.quantity)


@router.delete("/cart")
def empty_cart(user: User = Depends(current_user)):
    return commerce.clear_cart(user.id)


@router.post("/orders/preview")
def preview(user: User = Depends(current_user)):
    return commerce.preview_order(user.id)


@router.post("/orders", status_code=201)
def place(data: PlaceIn, user: User = Depends(current_user)):
    return commerce.place_order(user.id, data.confirmation_id, confirm_large_order=data.confirm_large_order)


@router.get("/orders")
def orders(user: User = Depends(current_user)):
    return commerce.list_orders(user.id)


@router.get("/orders/{order_id}")
def order(order_id: str, user: User = Depends(current_user)):
    return commerce.track_order(user.id, order_id)


@router.post("/orders/{order_id}/cancel")
def cancel(order_id: str, user: User = Depends(current_user)):
    return commerce.cancel_order(user.id, order_id)


@router.get("/events")
async def events(request: Request, user: User = Depends(current_user)):
    """Server-sent events: pushes each order status change."""
    async def stream():
        seen = {o.order_id: o.status for o in await asyncio.to_thread(commerce.list_orders, user.id)}
        ticks = 0
        while not await request.is_disconnected() and ticks < 300:
            await asyncio.sleep(3)
            ticks += 1
            for o in await asyncio.to_thread(commerce.list_orders, user.id, 5):
                if seen.get(o.order_id) != o.status:
                    seen[o.order_id] = o.status
                    yield f"data: {o.model_dump_json()}\n\n"
            if ticks % 5 == 0:
                yield ": keep-alive\n\n"
    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


@router.post("/chat")
async def chat(data: ChatIn, request: Request, token: str = Depends(bearer), user: User = Depends(current_user)):
    rate_limit(request, f"chat{user.id}", 40)
    genie = request.app.state.genie

    async def stream():
        async for event in genie.stream(user, token, data.message):
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.delete("/chat", status_code=204)
def reset_chat(user: User = Depends(current_user)):
    with Session() as s:
        row = s.get(ChatState, user.id)
        if row:
            s.delete(row)
            s.commit()
    commerce.clear_cart(user.id)


@router.get("/suggestions")
def suggestions(user: User = Depends(current_user)):
    """Time-of-day prompts plus the user's usual."""
    hour = datetime.now(commerce.IST).hour
    if 5 <= hour < 11:
        ideas = ["Breakfast: a masala dosa", "Something light under ₹250"]
    elif 11 <= hour < 16:
        ideas = ["A light lunch under ₹300", "Biryani for two"]
    elif 16 <= hour < 19:
        ideas = ["Street food snack under ₹250", "A dessert under ₹150"]
    else:
        ideas = ["Dinner under ₹350 in 30 minutes", "Kuch teekha khana chahiye"]
    usual = commerce.usual(user.id)
    if usual.name:
        ideas.insert(0, f"My usual from {usual.restaurant_name}")
    return ideas
