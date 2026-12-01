# 0004 — Immutable, strict domain models

- **Status:** Accepted (2026-11-30)

## Context
Partial updates must leave every untouched day byte-identical. LLM output may contain invented fields.
Money arithmetic must be exact.

## Decision
- All domain models extend `DomainModel`, which has `frozen=True`, `extra="forbid"` and `str_strip_whitespace=True`.
- Collections are `tuple`s, so nothing can be appended in place. Updates create new objects (`model_copy(update=...)`).
- Money fields are `Decimal`. Totals are computed in Python, never by the LLM.
- ISO/IANA codes are validated by **format** only (plus `zoneinfo` for timezones).
  Whether a code exists in our data is checked against the database, so no country or currency list is hardcoded.
- Business rules that need "today" (e.g. "dates must not be in the past") live in services with an injected clock,
  not in the models.

## Consequences
- Deep equality (`==`) is enough to prove that untouched days did not change.
- Code that builds models must pass tuples or lists. Pydantic converts lists to tuples.
