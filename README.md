# Twiggy Genie

Order food from any MCP-capable assistant, or from Twiggy's own chat.

- **Commerce API** (FastAPI): auth, profiles, search, menus, carts, orders, order-status simulator.
- **MCP server** at `/mcp` (Streamable HTTP, official Python SDK, bearer token per user).
- **Genie web app** at `/`: streaming chat, visible tool calls, live cart, live order tracking, voice, Hinglish.

All three run as one service.

**Live demo:** https://twiggy-genie-sg-6gw7.onrender.com (MCP endpoint: `https://twiggy-genie-sg-6gw7.onrender.com/mcp`)

## Run it

Needs Python 3.11 or newer.

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                                   # optional: add an LLM key
python run.py                                          # http://localhost:8000
```

The database is created and seeded on first start (SQLite, or Postgres via `DATABASE_URL`).

**Agent modes.** With `LLM_API_KEY` and `LLM_MODEL` set, Genie uses that model with tool calling. Without them it uses a
built-in rule planner, so the app, tests and evals run with no key. Both go through the same code guardrails.

## Get a test token

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
# {"token":"tg_..."}
```

Cities: Bengaluru, Chennai, Delhi, Hyderabad, Mumbai, Pune. Diets: `veg`, `jain`, `eggetarian`, `nonveg`.
A signed-in user can also copy their token from **MCP token** in the web app.

## Connect an MCP client

**MCP Inspector**

```bash
npx @modelcontextprotocol/inspector --cli http://localhost:8000/mcp --transport http \
  --header "Authorization: Bearer $TOKEN" --method tools/list
```

**Cursor** (`~/.cursor/mcp.json`)

```json
{"mcpServers": {"twiggy": {"url": "http://localhost:8000/mcp", "headers": {"Authorization": "Bearer tg_..."}}}}
```

**Claude Desktop** (`claude_desktop_config.json`, through the `mcp-remote` bridge)

```json
{"mcpServers": {"twiggy": {"command": "npx", "args": ["-y", "mcp-remote", "http://localhost:8000/mcp",
  "--header", "Authorization: Bearer tg_..."]}}}
```

**Scripted check** with the official Python client: `python scripts/mcp_smoke.py --url http://localhost:8000`

## Tools

| Tool | Does |
|---|---|
| `search_restaurants` | Filter by dish, cuisine, veg, price, rating, ETA, spice, allergens |
| `get_menu` | Menu with `allowed` and `blocked_reasons` per dish |
| `add_to_cart` | Refused for allergen, diet, closed restaurant or a second restaurant |
| `view_cart` | Cart, total, ETA |
| `preview_order` | Returns a single-use `confirmation_id`, valid 5 minutes |
| `place_order` | Needs that id; above ₹2,000 also `confirm_large_order=true` |
| `track_order`, `cancel_order` | Status; cancel while PLACED or ACCEPTED |
| `update_cart_item`, `get_usual` | Extras: edit quantities; most-ordered dish |

## Rules applied

- **ETA** = prep minutes + straight-line (haversine) distance at 20 km/h.
- **Closed** = `is_open: false`. Set `ENFORCE_OPEN_HOURS=true` to also apply `open_hours` in IST.
- One restaurant per cart. No delivery fee or tax: total = dish prices.
- Jain = vegetarian and `jain_friendly`. Veg excludes egg.

## Tests and evals

```bash
pytest
python evals/run_evals.py            # writes evals/results_rules.md, or results_llm.md with a key
```

With an LLM key, finished tasks are saved as they go. If a free-tier daily limit is hit, the run stops and writes a
report marked PARTIAL; run the same command later to continue. Use `--fresh` after changing code. Tasks are never
silently finished by the rule planner and counted as LLM results.

### Results with a real LLM

`openai/gpt-oss-120b` on Groq's free tier, 26 Dec 2026. **Partial run: 13 of 40 sample intents**, stopped by the daily
request limit. The 11 extra scenarios have not been run with the LLM.

| Metric | Value |
|---|---|
| Task success | 9/13 (69%) |
| Constraint violations | 0 |
| Avg tool calls per task | 4.62 |
| Latency p50 / p95 per task | 8.7 s / 36.3 s |
| LLM cost | $0 (free tier) |

Failures: intents 3, 5, 7 and 9. In each, no order preview was shown although a valid dish existed. Intent 5 also never
reached the second confirmation for a large order.

### Results with the built-in rule planner (no LLM)

| Metric | 40 sample intents | 11 extra scenarios |
|---|---|---|
| Task success | 40/40 | 11/11 |
| Constraint violations | 0 | 0 |

The rule planner was written and debugged against these intents, so this shows the flows work. It does not measure how
well it handles new phrasing, and it is not comparable with the LLM score.

"Success" includes correctly saying that something is unavailable. The judge checks this against the raw dataset files.

### An eval failure and what changed

The first LLM run passed 15 of 23, mostly failing with no preview shown. Reviewing the search code showed that queries
such as "jain food", "gluten free" or "vegetarian dinner" were matched against dish names and returned nothing. Search
now turns those words into filters, and the agent prompt says how to use `query`.

On the same first 13 intents the score was 8/13 before and 9/13 after. That is too small a sample to show the change
helped, and the bug was found by reading the code, not proven to be the cause of those failures.

## Deploy

`render.yaml` and `Dockerfile` are included. On Render: New, Blueprint, pick the repo, then set `DATABASE_URL`
(Neon or Supabase; free-tier disks are wiped on restart) and `LLM_API_KEY`. Run a single instance.

## Known limits

- An external MCP client's model can set `confirm_large_order=true` by itself. The server forces the extra step but
  cannot prove a human agreed. Genie can, because its code waits for two separate "yes" messages.
- `/api/eval/token` is public because the brief requires it (rate limited).
- Rate limits and per-user chat locks are in memory.
- Allergen safety relies on the dataset's labels, with a dish-name check as backup.
- Voice needs a browser with the Web Speech API (Chrome or Edge).
- Group ordering and weather suggestions are not built.
## Latest LLM eval, 27 Dec 2026

Groq openai/gpt-oss-120b, 25 of 40 sample intents: 19/25 passed (76%), 0 constraint violations, 5.08 tool calls per task, latency p50 6.4 s and p95 14.6 s, cost $0 on the free tier. These replace any earlier LLM figures above.

Failed intents: 3, 5, 7, 9, 14, 16 (no order preview). Cause found: blank model replies, seen when the provider rejected null tool arguments. A retry was added. Only intent 3 was rerun afterwards, and it still failed.
