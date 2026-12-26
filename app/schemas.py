"""Typed shapes returned by the REST API and the MCP tools."""
from pydantic import BaseModel


class DishOut(BaseModel):
    id: str
    name: str
    price: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    rating: float
    prep_minutes: int
    eta_minutes: int
    allowed: bool = True
    blocked_reasons: list[str] = []


class RestaurantOut(BaseModel):
    id: str
    name: str
    cuisine: str
    rating: float
    price_band: int
    is_open: bool
    distance_km: float
    eta_minutes: int
    matching_dishes: list[DishOut] = []


class SearchOut(BaseModel):
    city: str
    restaurants: list[RestaurantOut]
    excluded_for_safety: int = 0
    excluded_reasons: list[str] = []


class MenuOut(BaseModel):
    restaurant: RestaurantOut
    dishes: list[DishOut]


class LineOut(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    allergens: list[str]
    spice_level: int
    veg_type: str


class CartOut(BaseModel):
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    items: list[LineOut] = []
    total: int = 0
    eta_minutes: int = 0
    diet_applied: str
    allergens_applied: list[str]


class PreviewOut(BaseModel):
    confirmation_id: str
    expires_in_seconds: int
    cart: CartOut
    delivery_address: str
    over_budget: bool
    requires_large_order_confirmation: bool
    message: str


class OrderOut(BaseModel):
    order_id: str
    status: str
    restaurant_name: str
    items: list[LineOut]
    total: int
    delivery_address: str
    eta_minutes: int
    minutes_remaining: int
    can_cancel: bool


class UsualOut(BaseModel):
    dish_id: str | None = None
    name: str | None = None
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    times_ordered: int = 0
