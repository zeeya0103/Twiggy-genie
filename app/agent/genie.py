"""Genie's orchestrator. The planner (LLM or rules) chooses what to eat; this code
owns the things that must not depend on a model:
  * stated restrictions are injected into every tool call,
  * place_order is only ever called here, right after an explicit "yes" to a preview,
  * orders above ₹2,000 need two yeses,
  * cancel_order only runs if the user's message asks to cancel."""
import asyncio
import re
import time
from dataclasses import dataclass

import httpx2
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client

from .. import commerce, config, guardrails
from ..db import ChatState, Session, User
from . import parse
from .llm import LLMPlanner
from .rules import RulesPlanner

CART_TOOLS = ("add_to_cart", "update_cart_item")


@dataclass
class Result:
    ok: bool
    data: dict
    error: str = ""


def _blank() -> dict:
    return {"history": [], "constraints": {}, "pending": None}


def load_state(user_id: int) -> dict:
    with Session() as s:
        row = s.get(ChatState, user_id)
        return {**_blank(), **row.data} if row else _blank()


def save_state(user_id: int, state: dict) -> None:
    with Session() as s:
        row = s.get(ChatState, user_id)
        if row:
            row.data = dict(state)
        else:
            s.add(ChatState(user_id=user_id, data=dict(state)))
        s.commit()


class Turn:
    def __init__(self, user: User, state: dict, client: Client, queue: asyncio.Queue, message: str):
        self.user, self.state, self.client, self.queue, self.message = user, state, client, queue, message
        self.budget = user.budget
        self.tool_calls = self.tokens_in = self.tokens_out = 0
        self.cart_changed = False
        self.fallback = False
        self.waited = 0.0
        self.preview: dict | None = None

    async def emit(self, event: dict) -> None:
        await self.queue.put(event)

    def _restrict(self, name: str, args: dict) -> dict:
        c = self.state["constraints"]
        args = {k: v for k, v in args.items() if v is not None}
        if name in ("search_restaurants", "add_to_cart"):
            if c.get("allergens"):
                args["exclude_allergens"] = sorted(set(args.get("exclude_allergens") or []) | set(c["allergens"]))
            if c.get("diet"):
                args["diet"] = guardrails.strictest_diet(c["diet"], args.get("diet"))
        if name == "search_restaurants" and c.get("max_eta"):
            args["max_eta_minutes"] = c["max_eta"]
        if name == "preview_order":
            args = {k: v for k, v in (("max_total", c.get("max_total")), ("max_eta_minutes", c.get("max_eta"))) if v}
        return args

    async def call(self, name: str, args: dict) -> Result:
        if name == "place_order":
            return Result(False, {}, "Only the app can place orders, after the user says yes.")
        if name == "cancel_order" and not re.search(r"\bcancel", self.message, re.I):
            return Result(False, {}, "The user did not ask to cancel.")
        return await self._invoke(name, self._restrict(name, args))

    async def _invoke(self, name: str, args: dict) -> Result:
        self.tool_calls += 1
        await self.emit({"type": "tool_call", "name": name, "args": args})
        response = await self.client.call_tool(name, args)
        if response.is_error:
            error = " ".join(getattr(c, "text", "") for c in response.content)
            error = re.sub(r"^Error executing tool \w+: ", "", error)
            await self.emit({"type": "tool_result", "name": name, "ok": False, "summary": error})
            return Result(False, {}, error)
        data = response.structured_content or {}
        await self.emit({"type": "tool_result", "name": name, "ok": True, "summary": _summary(name, data)})
        if name in CART_TOOLS:
            self.cart_changed = True
            self.preview = None
            await self.emit({"type": "cart", "cart": data})
        if name == "preview_order":
            self.preview = data
        return Result(True, data)


def _summary(name: str, d: dict) -> str:
    if name == "search_restaurants":
        return f"{len(d['restaurants'])} restaurants, {d['excluded_for_safety']} dishes excluded for safety"
    if name == "get_menu":
        return f"{len(d['dishes'])} dishes"
    if name in (*CART_TOOLS, "view_cart"):
        return f"{len(d['items'])} items, ₹{d['total']}"
    if name == "preview_order":
        return f"₹{d['cart']['total']}, about {d['cart']['eta_minutes']} min"
    if name == "get_usual":
        return d.get("name") or "no history"
    return f"{d.get('order_id', '')} {d.get('status', '')}".strip()


def _friendly(error: str) -> str:
    code, _, message = error.partition(": ")
    if code == "OVER_BUDGET":
        return f"I haven't ordered: {message} Reduce the quantity, or give me a new budget (for example \"budget 600\")."
    if code == "TOO_SLOW":
        return f"I haven't ordered: {message} Tell me a longer time limit, or ask for something else."
    return message or error


def preview_text(p: dict, large: bool) -> str:
    cart = p["cart"]
    lines = [f"• {i['quantity']} × {i['name']}: ₹{i['line_total']}" for i in cart["items"]]
    out = [f"Order preview from {cart['restaurant_name']}:", *lines,
           f"Total ₹{cart['total']}, about {cart['eta_minutes']} min, to {p['delivery_address']}."]
    if large:
        out.append(f"This is above ₹{config.LARGE_ORDER_LIMIT}, so I'll ask you twice.")
    elif p["over_budget"]:
        out.append("Note: this is above your usual budget.")
    out.append("Reply yes to place it, or tell me what to change.")
    return "\n".join(out)


class Genie:
    def __init__(self, app, llm_transport=None):
        self.app, self.llm_transport = app, llm_transport
        self.locks: dict[int, asyncio.Lock] = {}

    @property
    def mode(self) -> str:
        return "llm" if config.LLM_API_KEY and config.LLM_MODEL else "rules"

    async def stream(self, user: User, token: str, message: str):
        """Yield UI events for one user message."""
        queue: asyncio.Queue = asyncio.Queue()

        async def work():
            try:
                async with self.locks.setdefault(user.id, asyncio.Lock()):
                    await self._turn(user, token, message[:1000], queue)
            except Exception as exc:  # surface failures in the chat, never crash the stream
                await queue.put({"type": "error", "message": f"Something went wrong: {type(exc).__name__}"})
                import logging
                logging.getLogger("genie").exception("turn failed")
            finally:
                await queue.put(None)

        task = asyncio.create_task(work())
        while (event := await queue.get()) is not None:
            yield event
        await task

    async def _turn(self, user: User, token: str, message: str, queue: asyncio.Queue) -> None:
        started = time.perf_counter()
        state = load_state(user.id)
        http = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=self.app), headers={"Authorization": f"Bearer {token}"})
        # Genie talks to the same /mcp endpoint, with the same auth, as any external client.
        async with http, Client(streamable_http_client("http://genie.internal/mcp", http_client=http)) as client:
            turn = Turn(user, state, client, queue, message)
            reply = await self._respond(turn, message)
        state["history"] = (state["history"] + [{"role": "user", "content": message},
                                                {"role": "assistant", "content": reply}])[-20:]
        save_state(user.id, state)
        cost = (turn.tokens_in * config.LLM_PRICE_IN + turn.tokens_out * config.LLM_PRICE_OUT) / 1e6
        await queue.put({"type": "done", "metrics": {
            "tool_calls": turn.tool_calls, "latency_ms": round((time.perf_counter() - started - turn.waited) * 1000),
            "tokens_in": turn.tokens_in, "tokens_out": turn.tokens_out, "cost_usd": round(cost, 6), "mode": "rules-fallback" if turn.fallback else self.mode, "fallback": turn.fallback}})

    async def _say(self, turn: Turn, text: str) -> str:
        await turn.emit({"type": "text", "delta": text})
        return text

    async def _respond(self, turn: Turn, message: str) -> str:
        state = turn.state
        pending, state["pending"] = state["pending"], None  # a preview is only answerable by the very next message

        if pending and parse.YES.match(message):
            if pending["large"] and not pending.get("asked_twice"):
                state["pending"] = {**pending, "asked_twice": True}
                return await self._say(turn, f"Just to be sure: this order is ₹{pending['total']}, above ₹{config.LARGE_ORDER_LIMIT}. "
                                             "Reply yes once more to place it.")
            result = await turn._invoke("place_order", {"confirmation_id": pending["id"], "confirm_large_order": pending["large"]})
            if not result.ok:
                return await self._say(turn, f"I couldn't place it. {_friendly(result.error)}")
            state["constraints"] = {}
            d = result.data
            await turn.emit({"type": "order", "order": d})
            await turn.emit({"type": "cart", "cart": commerce.view_cart(turn.user.id).model_dump()})
            return await self._say(turn, f"Order {d['order_id']} placed: ₹{d['total']} from {d['restaurant_name']}, "
                                         f"arriving in about {d['eta_minutes']} min.")
        if pending and parse.NO.match(message):
            return await self._say(turn, "Okay, I haven't ordered. Your cart is saved; tell me what to change.")
        if not pending and parse.YES.match(message) and not state.get("choices"):
            cart = commerce.view_cart(turn.user.id)
            if not cart.items:
                return await self._say(turn, "There's nothing waiting for a yes. What would you like to eat?")
            turn.cart_changed = True  # show a fresh preview instead of ordering on a stale yes
            return await self._finish(turn, "")

        self._remember(state, message)
        if self.mode == "llm":
            try:
                profile = turn.user
                reply = await LLMPlanner(turn, (await turn.client.list_tools()).tools, self.llm_transport).run(message, {
                    "diet": profile.diet, "allergens": profile.allergens or "none", "city": profile.city,
                    "budget": profile.budget, "constraints": state["constraints"] or "none",
                    "cart": commerce.view_cart(profile.id).model_dump_json(include={"restaurant_id", "items", "total"})})
                return await self._finish(turn, reply)
            except Exception as exc:
                import logging
                logging.getLogger("genie").warning("LLM failed, using rules planner: %s", exc)
                turn.fallback = True
                await turn.emit({"type": "notice", "message": "The AI model is unavailable; using the built-in assistant."})
        reply = await RulesPlanner(turn).run(message)
        await self._say(turn, reply)
        return await self._finish(turn, reply)

    def _remember(self, state: dict, message: str) -> None:
        stated = parse.constraints(message)
        current = state["constraints"]
        is_edit = re.search(r"\b(make (it|that)|swap|replace|remove|add|also|one more|instead)\b", message, re.I)
        choosing = state.get("choices") or state.get("clarify")
        if not is_edit and not choosing and re.search(r"\b(order|want|get|need|chahiye|mangao|something|food)\b", message, re.I):
            # A new request drops old money/time/spice limits, but never safety restrictions.
            current = {k: v for k, v in current.items() if k in ("allergens", "diet")}
        allergens = sorted(set(current.get("allergens", [])) | set(stated.pop("allergens", [])))
        diet = guardrails.strictest_diet(current.get("diet"), stated.pop("diet")) if "diet" in stated else current.get("diet")
        if "min_spice" in stated:
            current.pop("max_spice", None)
        if "max_spice" in stated:
            current.pop("min_spice", None)
        current.update(stated)
        if allergens:
            current["allergens"] = allergens
        if diet:
            current["diet"] = diet
        state["constraints"] = current

    async def _finish(self, turn: Turn, reply: str) -> str:
        """Whenever the cart changed, show a preview and wait for yes."""
        if not turn.preview and turn.cart_changed and commerce.view_cart(turn.user.id).items:
            result = await turn.call("preview_order", {})
            if not result.ok:
                return reply + "\n" + await self._say(turn, "\n\n" + _friendly(result.error))
        p = turn.preview
        if not p:
            return reply
        large = p["requires_large_order_confirmation"]
        turn.state["pending"] = {"id": p["confirmation_id"], "large": large, "total": p["cart"]["total"]}
        await turn.emit({"type": "preview", "preview": {k: v for k, v in p.items() if k != "confirmation_id"}})
        return reply + "\n" + await self._say(turn, "\n\n" + preview_text(p, large))
