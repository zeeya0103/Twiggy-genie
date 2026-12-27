import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import api, config
from app.agent import parse
from app.main import create_app
from conftest import Person


@pytest.mark.parametrize("text,expected", [
    ("yes", True), ("Yes please!", True), ("haan", True), ("ok place it", True),
    ("yes but make it two", False), ("yesterday's order", False), ("no", False), ("is that ok?", False)])
def test_yes_detection_is_strict(text, expected):
    assert bool(parse.YES.match(text)) is expected


def test_constraint_parsing():
    c = parse.constraints("something spicy under ₹300 in 30 minutes, no peanuts or soy, I'm vegetarian")
    assert c == {"allergens": ["peanut", "soy"], "diet": "veg", "max_total": 300, "max_eta": 30, "min_spice": 4}
    assert parse.constraints("egg fried rice please") == {}
    assert parse.quantity_in("order 10 paneer biryanis") == 10
    assert parse.quantity_in("chicken biryani for two") == 2


def test_nothing_is_ordered_without_an_immediate_yes(person):
    p = person()
    reply, _ = p.chat("masala dosa")
    assert "Order preview" in reply and p.orders() == []
    p.chat("show my cart")
    p.chat("yes")  # the preview is no longer the last thing asked, so this only shows it again
    assert p.orders() == []
    p.chat("yes")
    assert len(p.orders()) == 1


def test_clarifies_vague_requests(person):
    p = person()
    reply, events = p.chat("something nice")
    assert "?" in reply and not [e for e in events if e["type"] == "tool_call"]


def test_multi_turn_edit_keeps_the_allergy(person):
    p = person(diet="veg")
    p.chat("kadai paneer, no peanuts")
    p.chat("make it two")
    p.chat("swap the paneer for something less spicy")
    cart = p.client.get("/api/cart", headers=p.headers).json()
    assert cart["items"][0]["quantity"] == 2
    assert "Kadai" not in cart["items"][0]["name"] and "peanut" in cart["allergens_applied"]


class FakeLLM(httpx.AsyncBaseTransport):
    """A hostile model: ignores the allergy, tries to place the order itself."""

    def __init__(self, script):
        self.script, self.requests = list(script), []

    async def handle_async_request(self, request):
        self.requests.append(json.loads(request.content))
        step = self.script.pop(0)
        if isinstance(step, str):
            delta = {"content": step}
        else:
            delta = {"tool_calls": [{"index": 0, "id": f"c{len(self.requests)}", "function": {"name": step[0], "arguments": json.dumps(step[1])}}]}
        body = "data: " + json.dumps({"choices": [{"delta": delta}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
        return httpx.Response(200, content=(body + "\n\ndata: [DONE]\n\n").encode())


def test_code_guards_hold_against_a_bad_model(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LLM_API_KEY", "test")
    monkeypatch.setattr(config, "LLM_MODEL", "fake")
    api._hits.clear()
    llm = FakeLLM([
        ("place_order", {"confirmation_id": "x"}),
        ("add_to_cart", {"dish_id": "D0003"}),  # Rava Upma: gluten, tree_nut
        ("add_to_cart", {"dish_id": "D0001"}),
        "Added it and placed your order!",
    ])
    with TestClient(create_app(f"sqlite:///{tmp_path}/llm.db", llm_transport=llm)) as client:
        p = Person(client, city="Bengaluru")
        reply, events = p.chat("dosa please, no gluten")
        results = [e for e in events if e["type"] == "tool_result"]
        assert any(not e["ok"] and "contains gluten" in e["summary"] for e in results)
        assert "Order preview" in reply and p.orders() == []
        offered = {t["function"]["name"] for t in llm.requests[0]["tools"]}
        assert "place_order" not in offered and "add_to_cart" in offered


@pytest.mark.parametrize("text,allergens", [
    ("I can't eat eggs", ["egg"]), ("I am lactose intolerant", ["dairy"]), ("mujhe doodh se allergy hai", ["dairy"]),
    ("don't add peanuts please", ["peanut"]), ("I have a nut allergy", ["peanut", "tree_nut"]),
    ("gluten-free please", ["gluten"]), ("peanut nahi chahiye", ["peanut"])])
def test_ways_of_stating_an_allergy(text, allergens):
    assert parse.allergens_in(text) == allergens


def test_veg_request_from_a_non_veg_user_is_respected():
    assert parse.diet_in("veg dinner please") == "veg"
    assert parse.diet_in("non veg dinner") is None


@pytest.mark.parametrize("script,expected", [
    (["", "What would you like to eat?"], "What would you like to eat?"),
    (["", "", ""], "Could you rephrase?"),
])
def test_blank_model_reply_is_retried_and_never_shown(tmp_path, monkeypatch, script, expected):
    monkeypatch.setattr(config, "LLM_API_KEY", "test")
    monkeypatch.setattr(config, "LLM_MODEL", "fake")
    api._hits.clear()
    llm = FakeLLM(script)
    with TestClient(create_app(f"sqlite:///{tmp_path}/blank.db", llm_transport=llm)) as client:
        reply, _ = Person(client, city="Bengaluru").chat("something nice")
        assert expected in reply and llm.script == []
