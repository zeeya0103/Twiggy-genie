# Architecture

```
 Claude / Cursor / Inspector ──┐  Streamable HTTP + bearer
                               ├──►  /mcp  (MCP tools) ──┐
 Browser ──► /api/chat ──► Genie ┘                        ├──► commerce.py ──► guardrails.py ──► DB
 Browser ──► /api/* (REST, SSE) ─────────────────────────┘
```

| File | Role |
|---|---|
| `app/commerce.py` | All business rules. The only code that touches carts and orders |
| `app/guardrails.py` | Allergen and diet checks, text sanitising |
| `app/mcp_server.py` | Typed tools over `commerce`, token verification |
| `app/api.py` | Auth, profile, REST, chat stream, order events |
| `app/agent/genie.py` | Orchestrator: restrictions, confirmation gate, preview |
| `app/agent/llm.py` / `rules.py` | Interchangeable planners |

## Why the confirmation id lives in code

A prompt saying "always ask first" is a request to a model, and injected menu text is also a request to a model.
The id is a database row instead:

- bound to one user, to a hash of the cart, prices and address, and to a 5 minute expiry;
- single use, claimed with an atomic `UPDATE ... WHERE used_at IS NULL`;
- replaced by any newer preview, and useless after any cart change;
- restaurant, allergen and diet checks run again when the order is placed.

Genie goes further: its model is never given `place_order`, and never sees the id. The orchestrator stores it and calls
`place_order` itself only when the very next user message is a plain "yes" (a strict full-match, so "yes but make it
two" is not a yes).

## How the agent decides to ask or act

It asks when there is nothing to choose food by: no dish, cuisine, restaurant, budget, time, spice, diet or allergy
("something nice"), or an edit with nothing to edit ("make it two" on an empty cart). One question, then the answer is
read together with the original request. Otherwise it acts, because the preview is a free chance to correct it. In LLM
mode the same policy is in the system prompt; in rule mode it is code.

## Guardrails

- **Restrictions only tighten.** Profile plus anything said in the chat or passed to a tool. Stated allergies are stored
  on the cart and by Genie, and injected into tool calls whatever the model sends.
- **Injected restaurant text.** Descriptions are never returned by any tool. Names pass through a sanitiser. No tool can
  change the delivery address, and no tool result can produce a "yes".
- **Money.** Stated budget and time limits are passed to `preview_order`, which refuses to issue an id beyond them.
  Above ₹2,000 needs a second confirmation. The profile's default budget guides search and warns, but does not block.
- **Cancel** runs from Genie only if the user's message asks for it.

## Auth and data

Passwords: scrypt with a per-user salt. Tokens: random 256-bit, only the SHA-256 stored, expiring, revoked on logout.
Every query is filtered by user id; another user's order or confirmation id behaves as not found.

Tables: `users, auth_tokens, restaurants, dishes, carts, cart_items, confirmations, orders, chat_states`.
Order items are snapshotted as JSON so history does not change with the menu.

## Genie uses the same MCP tools

Genie is an MCP client of this server's own `/mcp`, with the signed-in user's token (over an in-process ASGI transport,
so no network hop). Anything an outside assistant can do, Genie does the same way.

## Trade-offs

One service and server-rendered static files instead of a separate frontend: one deploy, no build step. A small
hand-written tool loop instead of an agent framework: the confirmation and restriction logic stays visible. The
simulator advances status from elapsed time, so it survives restarts.
