# 0003 — Outbound/return transport in the budget: explicit flag

- **Status:** Accepted (2026-11-30)
- **Decision ID:** D4

## Context
Users often state a budget without saying whether it covers getting to the destination and back.
Guessing either way makes the budget check wrong for some users.

## Decision
`TripRequest.includes_outbound_transport: bool`, default `false`. The agent asks when the request is ambiguous
and the difference matters. When `true`, the cost estimator adds outbound and return transport lines.

## Consequences
- The default plans for the local trip only, which matches the MVP (no flight or train providers).
- When the flag is `true`, outbound costs are estimates, because no booking provider confirms them.
