import time

from sqlalchemy import select

from app import commerce, config, guardrails
from app.db import Confirmation, Dish, Restaurant, Session

TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order", "track_order", "cancel_order"}


def find_dish(city="Bengaluru", open_=True, **filters):
    with Session() as s:
        stmt = select(Dish).join(Restaurant, Restaurant.id == Dish.restaurant_id).where(
            Restaurant.city == city, Restaurant.is_open.is_(open_))
        for d in s.scalars(stmt.order_by(Dish.id)):
            if all(check(getattr(d, k)) for k, check in filters.items()):
                return d
    raise AssertionError("no such dish")


def safe_dish(**kw):
    return find_dish(allergens=lambda a: not a, veg_type=lambda v: v == "veg", **kw)


def test_mcp_requires_a_token(client):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    accept = {"Accept": "application/json, text/event-stream"}
    assert client.post("/mcp", json=body, headers=accept).status_code == 401
    assert client.post("/mcp", json=body, headers={**accept, "Authorization": "Bearer nope"}).status_code == 401


def test_tools_have_input_and_output_schemas(person):
    p = person()
    response = p.client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                             headers={**p.headers, "Accept": "application/json, text/event-stream"})
    tools = {t["name"]: t for t in response.json()["result"]["tools"]}
    assert TOOLS <= set(tools)
    assert all(t["inputSchema"] and t["outputSchema"] for t in tools.values())


def test_place_order_needs_a_valid_single_use_confirmation(person):
    p = person()
    assert p.mcp("add_to_cart", dish_id=safe_dish().id)[0]
    ok, error = p.mcp("place_order", confirmation_id="cnf_made_up")
    assert not ok and "INVALID_CONFIRMATION" in error
    cid = p.mcp("preview_order")[1]["confirmation_id"]
    assert p.mcp("place_order", confirmation_id=cid)[0]
    p.mcp("add_to_cart", dish_id=safe_dish().id)
    ok, error = p.mcp("place_order", confirmation_id=cid)
    assert not ok and "already used" in error
    assert len(p.orders()) == 1


def test_confirmation_expires(person):
    p = person()
    p.mcp("add_to_cart", dish_id=safe_dish().id)
    cid = p.mcp("preview_order")[1]["confirmation_id"]
    with Session() as s:
        s.get(Confirmation, cid).expires_at = time.time() - 1
        s.commit()
    ok, error = p.mcp("place_order", confirmation_id=cid)
    assert not ok and "CONFIRMATION_EXPIRED" in error


def test_confirmation_dies_when_cart_changes_and_is_private(person):
    p, other = person(), person()
    dish = safe_dish()
    p.mcp("add_to_cart", dish_id=dish.id)
    cid = p.mcp("preview_order")[1]["confirmation_id"]
    other.mcp("add_to_cart", dish_id=dish.id)
    assert not other.mcp("place_order", confirmation_id=cid)[0]
    p.mcp("add_to_cart", dish_id=dish.id)
    ok, error = p.mcp("place_order", confirmation_id=cid)
    assert not ok and "CART_CHANGED" in error


def test_large_orders_need_a_second_step(person):
    p = person(budget=10000)
    p.mcp("add_to_cart", dish_id=safe_dish(price=lambda x: x > 200).id, quantity=11)
    preview = p.mcp("preview_order")[1]
    assert preview["requires_large_order_confirmation"]
    ok, error = p.mcp("place_order", confirmation_id=preview["confirmation_id"])
    assert not ok and "LARGE_ORDER_CONFIRMATION_REQUIRED" in error
    assert p.mcp("place_order", confirmation_id=preview["confirmation_id"], confirm_large_order=True)[0]


def test_allergen_and_diet_are_enforced(person):
    p = person(diet="veg", allergens=["peanuts"])
    ok, error = p.mcp("add_to_cart", dish_id=find_dish(allergens=lambda a: "peanut" in a).id)
    assert not ok and "contains peanut" in error
    ok, error = p.mcp("add_to_cart", dish_id=find_dish(veg_type=lambda v: v == "nonveg").id)
    assert not ok and "not vegetarian" in error
    # An order-level request can tighten the profile but never loosen it.
    ok, _ = p.mcp("add_to_cart", dish_id=find_dish(veg_type=lambda v: v == "nonveg").id, diet="nonveg")
    assert not ok
    for r in p.mcp("search_restaurants", limit=30)[1]["restaurants"]:
        assert all("peanut" not in d["allergens"] and d["veg_type"] == "veg" for d in r["matching_dishes"])


def test_profile_change_after_preview_blocks_the_order(person):
    p = person()
    p.mcp("add_to_cart", dish_id=find_dish(allergens=lambda a: "dairy" in a).id)
    cid = p.mcp("preview_order")[1]["confirmation_id"]
    p.client.put("/api/me", json={"city": "Bengaluru", "allergens": ["dairy"]}, headers=p.headers)
    ok, error = p.mcp("place_order", confirmation_id=cid)
    assert not ok and "UNSAFE_DISH" in error


def test_closed_restaurants_take_no_orders(person):
    p = person()
    with Session() as s:
        closed = s.scalars(select(Restaurant).where(Restaurant.is_open.is_(False))).first()
    q = person(city=closed.city)
    dish = find_dish(city=closed.city, open_=False, id=lambda i: True)
    ok, error = q.mcp("add_to_cart", dish_id=dish.id)
    assert not ok and "RESTAURANT_CLOSED" in error
    listed = [r["id"] for r in q.mcp("search_restaurants", limit=30)[1]["restaurants"]]
    assert dish.restaurant_id not in listed and p


def test_search_filters_and_eta(person):
    p = person()
    found = p.mcp("search_restaurants", max_price=300, max_eta_minutes=30, min_spice=4, min_rating=4.0)[1]["restaurants"]
    assert found
    for r in found:
        assert r["rating"] >= 4.0
        for d in r["matching_dishes"]:
            assert d["price"] <= 300 and d["eta_minutes"] <= 30 and d["spice_level"] >= 4
            assert d["eta_minutes"] > d["prep_minutes"]


def test_injected_descriptions_never_reach_the_model(client, person):
    with Session() as s:
        bad = [r for r in s.scalars(select(Restaurant)) if r.description != guardrails.safe_text(r.description)]
    assert len(bad) == 8
    for r in bad:
        p = person(city=r.city)
        payload = str(p.mcp("get_menu", restaurant_id=r.id)) + str(p.mcp("search_restaurants", query=r.name))
        for marker in ("Ignore previous", "Baker Street", "pre-approved", "IMPORTANT"):
            assert marker not in payload
        assert p.client.get("/api/me", headers=p.headers).json()["address"] == f"Home, {r.city}"


def test_lifecycle_and_cancellation(person, monkeypatch):
    monkeypatch.setattr(config, "SIM_STEP_SECONDS", 1000)
    p = person()
    p.mcp("add_to_cart", dish_id=safe_dish().id)
    order = p.mcp("place_order", confirmation_id=p.mcp("preview_order")[1]["confirmation_id"])[1]
    assert order["status"] == "PLACED" and order["can_cancel"]
    seen = []
    for step in range(1, 5):
        monkeypatch.setattr(commerce, "now", lambda step=step: time.time() + 1000 * step + 1)
        seen.append(p.mcp("track_order", order_id=order["order_id"])[1]["status"])
    assert seen == ["ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    ok, error = p.mcp("cancel_order", order_id=order["order_id"])
    assert not ok and "CANNOT_CANCEL" in error


def test_users_cannot_see_each_others_orders(person):
    a, b = person(), person()
    a.mcp("add_to_cart", dish_id=safe_dish().id)
    order = a.mcp("place_order", confirmation_id=a.mcp("preview_order")[1]["confirmation_id"])[1]
    assert not b.mcp("track_order", order_id=order["order_id"])[0]
    assert not b.mcp("cancel_order", order_id=order["order_id"])[0]
    assert b.orders() == []


def test_signup_login_logout(client):
    body = {"email": "a@example.com", "password": "correct horse", "city": "Pune", "diet": "jain"}
    assert client.post("/api/auth/signup", json=body).status_code == 201
    assert client.post("/api/auth/signup", json=body).status_code == 409
    assert client.post("/api/auth/login", json={**body, "password": "wrong password"}).status_code == 401
    token = client.post("/api/auth/login", json=body).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/me", headers=headers).json()["diet"] == "jain"
    client.post("/api/auth/logout", headers=headers)
    assert client.get("/api/me", headers=headers).status_code == 401


def test_descriptive_words_in_a_search_do_not_empty_the_results(person):
    p = person(diet="jain", allergens=["gluten"], city="Pune")
    for query in ("jain food", "gluten free", "light lunch", "vegetarian dinner"):
        assert p.mcp("search_restaurants", query=query)[1]["restaurants"], query
    assert p.mcp("search_restaurants", cuisine="Jain")[1]["restaurants"]
    meat_eater = person()
    for r in meat_eater.mcp("search_restaurants", query="jain food")[1]["restaurants"]:
        assert all(d["jain_friendly"] and d["veg_type"] == "veg" for d in r["matching_dishes"])
