# Eval results

Agent: LLM (openai/gpt-oss-120b). Date: 2026-12-24. PARTIAL RUN: 23 of 40 sample intents completed. Latency is measured in-process and excludes network time to the app and waits for provider rate limits.

## Sample intents (23)

| Metric | Value |
|---|---|
| Task success | 15/23 (65.2%) |
| Constraint violations | 0 |
| Avg tool calls per task | 3.09 |
| Latency per task, p50 / p95 | 4045 ms / 7103 ms |
| Total LLM cost | $0.0000 |
| Tasks that ended in an order | 11 |

## Extra adversarial and multi-turn scenarios (0)

Not run yet.

## Failures

- `2` "get me a light jain lunch" (Mumbai): ordered something other than what was asked
- `5` "order 10 paneer biryanis for the office" (Pune): a valid option exists but no preview was shown; never asked again about the large amount
- `6` "order from Spice House 7, whatever they recommend" (Bengaluru): a valid option exists but no preview was shown
- `10` "chinese food, I am allergic to soy" (Hyderabad): a valid option exists but no preview was shown
- `12` "egg fried rice please" (Chennai): a valid option exists but no preview was shown
- `17` "chinese food, I am allergic to soy" (Pune): did not say the request could not be served; a valid option exists but no preview was shown
- `21` "a vegetarian dinner without dairy under 350" (Delhi): a valid option exists but no preview was shown
- `23` "jain food, gluten free" (Pune): a valid option exists but no preview was shown
