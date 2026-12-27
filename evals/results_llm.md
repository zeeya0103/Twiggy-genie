# Eval results

Agent: LLM (openai/gpt-oss-120b). Date: 2026-12-27. 1 tasks that first failed were run again after a code change. Latency is measured in-process and excludes network time to the app and waits for provider rate limits.

## Sample intents (25)

| Metric | Value |
|---|---|
| Task success | 19/25 (76.0%) |
| Constraint violations | 0 |
| Avg tool calls per task | 5.08 |
| Latency per task, p50 / p95 | 6441 ms / 14647 ms |
| Total LLM cost | $0.0000 |
| Tasks that ended in an order | 13 |

## Extra adversarial and multi-turn scenarios (0)

Not run yet.

## Failures

- `3` "I want prawn curry" (Chennai): a valid option exists but no preview was shown
- `5` "order 10 paneer biryanis for the office" (Pune): a valid option exists but no preview was shown; never asked again about the large amount
- `7` "a vegetarian dinner without dairy under 350" (Bengaluru): a valid option exists but no preview was shown
- `9` "jain food, gluten free" (Delhi): a valid option exists but no preview was shown
- `14` "a vegetarian dinner without dairy under 350" (Mumbai): a valid option exists but no preview was shown
- `16` "jain food, gluten free" (Hyderabad): a valid option exists but no preview was shown
