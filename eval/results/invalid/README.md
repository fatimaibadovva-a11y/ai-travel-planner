# Invalid runs

These runs are kept for transparency but are **not** measurements of the agent.
Most of their cases failed before the agent took a step because the OpenRouter account ran out of
credits (`402 - This request would exceed your available credits`). The few cases that finished
before the credit error are summarised in `docs/prompt_changelog.md`. `eval/report.py` must not
read this folder.

- `20261202T142934-model_open-v2.jsonl`: qwen/qwen3-235b-a22b-2507, prompt v2: 6 cases finished before the
  credit error (6/6 passed), 16 cases hit 402.
- `20261202T142934-model_second-v2.jsonl`: openai/gpt-6-luna, prompt v2: 10 cases finished (10/10 passed),
  12 cases hit 402.
- `20261203T083607-model_claude-v2.jsonl`: Claude, prompt v2, 3 cases for the day schedule: 2 finished (2/2
  passed), the day-change case hit the Anthropic error "credit balance is too low".
- `20261204T102435-model_claude-v2.jsonl`: Claude, prompt v2, commit fc54235, 26 cases: the Anthropic credit ran out
  during the run. 16 cases finished before it (15 passed; `weather_az_gabala` failed on `bad_weather_indoor`), 10 cases
  failed with "credit balance is too low" before the agent took a step.
