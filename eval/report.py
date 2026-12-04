"""Build docs/evaluation_report.md and docs/evaluation_chart.html from eval/results/*.jsonl.

Usage: python eval/report.py

For each (model, prompt version) the latest run that covers all cases in eval/test_cases.yaml is
used. Runs in eval/results/invalid/ are ignored.
"""

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import plotly.graph_objects as go
from plotly.subplots import make_subplots

sys.path.insert(0, str(Path(__file__).parent))
from run_eval import RESULTS_DIR, load_cases  # noqa: E402

DOCS = Path(__file__).parents[1] / "docs"
REPORT = DOCS / "evaluation_report.md"
CHART = DOCS / "evaluation_chart.html"
LLM_TOOLS = {"get_weather", "search_places", "distance"}

Record = dict[str, Any]

# Root cause and planned fix of failures we have analysed, by (case id, failed check).
# A failure that is not listed is reported as "not analysed yet".
KNOWN_FAILURES: dict[tuple[str, str], tuple[str, str]] = {
    ("simple_az_gabala", "mentions_estimates"): (
        "The sentence about estimated prices is written by the LLM. Qwen wrote "
        '"Bütün qiymətlər nümunə təşkil edir" ("all prices are examples"), which does not say '
        "estimate; the rest of the plan, costs and budget were correct.",
        "Code adds the fixed estimates sentence (AZ/EN) to every plan answer, as the token-limit "
        "fallback answer already does, so it no longer depends on the model.",
    ),
}


def load_runs() -> dict[tuple[str, str], list[Record]]:
    """Latest full run per (model_name, prompt_version)."""
    case_count = len(load_cases())
    runs: dict[tuple[str, str], list[Record]] = {}
    for path in sorted(RESULTS_DIR.glob("*.jsonl")):  # names start with a timestamp
        records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        if len(records) == case_count:
            key = (records[0]["model_name"], records[0]["prompt_version"])
            runs[key] = records  # later files overwrite earlier ones
    return runs


def metrics(records: list[Record], expected_tools: dict[str, list[str]]) -> dict[str, Any]:
    with_tools = [r for r in records if expected_tools[r["test_id"]]]
    tool_hits = sum(
        _in_order(expected_tools[r["test_id"]], r.get("tool_order", [])) for r in with_tools
    )
    llm_calls = [c for r in records for c in r["tool_calls"] if c["name"] in LLM_TOOLS]
    ok_calls = sum(c["status"] == "ok" for c in llm_calls)
    # Only real invented ids count; the same check also fails when there is no plan at all.
    invented_ids = sum(
        "not returned by search_places" in (r["failure_reason"] or "") for r in records
    )
    durations = [r["duration_s"] for r in records]
    costs = [r["cost_usd"] for r in records if r["cost_usd"] is not None]
    return {
        "cases": len(records),
        "passed": sum(r["passed"] for r in records),
        "success": sum(r["passed"] for r in records) / len(records),
        "tool_selection": tool_hits / len(with_tools) if with_tools else None,
        "parameter": ok_calls / len(llm_calls) if llm_calls else None,
        "tool_errors": len(llm_calls) - ok_calls,
        "invented_ids": invented_ids,
        "steps": statistics.mean(r["steps"] for r in records),
        "latency": statistics.mean(durations),
        "latency_p90": statistics.quantiles(durations, n=10)[-1]
        if len(durations) > 1
        else durations[0],
        "cost": statistics.mean(costs) if costs else None,
        "cost_total": sum(costs) if costs else None,
        "input_tokens": statistics.mean(r["input_tokens"] for r in records),
        "output_tokens": statistics.mean(r["output_tokens"] for r in records),
    }


def commit_label(records: list[Record]) -> str:
    """Commit of a run, e.g. "ab12cd3" or "ab12cd3 (dirty)"; older runs have no commit."""
    commit = records[0].get("git_commit", "unknown")
    return f"{commit} (dirty)" if records[0].get("dirty") else commit


def commit_warning(runs: dict[tuple[str, str], list[Record]]) -> str:
    commits = sorted({commit_label(records) for records in runs.values()})
    if len(commits) <= 1:
        return ""
    return (
        "\n\n**Warning:** these runs come from different code versions "
        f"({', '.join(commits)}), so their numbers are not strictly comparable."
    )


def _in_order(expected: list[str], actual: list[str]) -> bool:
    remaining = iter(actual)
    return all(any(name == tool for tool in remaining) for name in expected)


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value:.0%}"


def _usd(value: float | None, digits: int = 4) -> str:
    return "-" if value is None else f"${value:.{digits}f}"


def table(rows: list[tuple[str, dict[str, Any]]]) -> str:
    lines = [
        "| Model · prompt | Passed | Success | Tool selection | Parameters | Tool-call errors | "
        "Invented place_ids | Avg steps | Avg latency (p90) | Cost / task |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for label, m in rows:
        lines.append(
            f"| {label} | {m['passed']}/{m['cases']} | {_pct(m['success'])} | "
            f"{_pct(m['tool_selection'])} | {_pct(m['parameter'])} | {m['tool_errors']} | "
            f"{m['invented_ids']} | {m['steps']:.1f} | "
            f"{m['latency']:.1f}s ({m['latency_p90']:.1f}s) | "
            f"{_usd(m['cost'])} |"
        )
    return "\n".join(lines)


def failures(runs: dict[tuple[str, str], list[Record]]) -> str:
    lines = ["| Model · prompt | Case | Language | Failed checks |", "|---|---|---|---|"]
    count = 0
    for (model, prompt), records in sorted(runs.items()):
        for r in records:
            if not r["passed"]:
                count += 1
                reason = (r["failure_reason"] or "").replace("|", "/")[:220]
                lines.append(
                    f"| {model} · {prompt} | `{r['test_id']}` | {r['language']} | {reason} |"
                )
    return "\n".join(lines) if count else "No failed cases in the runs above."


def known_failures(runs: dict[tuple[str, str], list[Record]]) -> str:
    """Every failed case with what happened, the root cause and the planned fix."""
    blocks = []
    for (model, prompt), records in sorted(runs.items()):
        for r in records:
            if r["passed"]:
                continue
            failed = [name for name, ok in r["checks"].items() if not ok]
            reasons = (r["failure_reason"] or "").split("; ")
            for name in failed or ["unknown"]:
                cause, fix = KNOWN_FAILURES.get(
                    (r["test_id"], name), ("Not analysed yet.", "Not decided yet.")
                )
                what = next((x for x in reasons if x.startswith(f"{name}:")), r["failure_reason"])
                blocks.append(
                    f"- **`{r['test_id']}`** ({r['language']}, {model} · {prompt}, check "
                    f"`{name}`)\n  - What happened: {what}\n  - Root cause: {cause}\n"
                    f"  - Planned fix: {fix}"
                )
    return "\n".join(blocks) if blocks else "None: every case passed in the runs above."


def chart(rows: list[tuple[str, dict[str, Any]]]) -> None:
    labels = [label for label, _ in rows]
    figure = make_subplots(
        rows=1,
        cols=2,
        subplot_titles=(
            f"Success rate ({rows[0][1]['cases']} cases)",
            "Cost per task (USD, log scale)",
        ),
    )
    figure.add_trace(
        go.Bar(x=labels, y=[m["success"] * 100 for _, m in rows],
               text=[f"{m['passed']}/{m['cases']}" for _, m in rows], name="success %"),
        row=1, col=1,
    )  # fmt: skip
    figure.add_trace(
        go.Bar(x=labels, y=[m["cost"] or 0 for _, m in rows],
               text=[_usd(m["cost"]) for _, m in rows], name="cost / task"),
        row=1, col=2,
    )  # fmt: skip
    figure.update_yaxes(range=[0, 105], title_text="%", row=1, col=1)
    figure.update_yaxes(type="log", title_text="USD", row=1, col=2)
    figure.update_layout(showlegend=False, height=480, title="AI Travel Planner: model comparison")
    figure.write_html(CHART, include_plotlyjs="cdn")


def model_choice(
    runs: dict[tuple[str, str], list[Record]], expected_tools: dict[str, list[str]]
) -> str:
    """Rank the latest prompt version's runs: success first, then cost, then latency."""
    latest = max(prompt for _, prompt in runs)
    ranked = sorted(
        (
            (model, metrics(records, expected_tools))
            for (model, prompt), records in runs.items()
            if prompt == latest
        ),
        key=lambda item: (-item[1]["success"], item[1]["cost"] or 0, item[1]["latency"]),
    )
    best_model, best = ranked[0]
    lines = [f"Ranking on prompt {latest} (success, then cost per task, then latency):", ""]
    for position, (model, m) in enumerate(ranked, start=1):
        lines.append(
            f"{position}. **{model}**: {m['passed']}/{m['cases']} passed, "
            f"{_usd(m['cost'])} per task, {m['latency']:.1f}s average ({m['steps']:.1f} steps)."
        )
    tied = [m for m, x in ranked[1:] if x["success"] == best["success"]]
    costs = [m["cost"] for _, m in ranked if m["cost"] is not None]
    reason = f"highest success rate on prompt {latest}"
    if tied:
        reason += f" (tied with {', '.join(tied)}), then the lowest cost per task"
    if best["cost"] and costs:
        reason += (
            f"; the most expensive model costs {max(costs) / best['cost']:.0f}x as much per task"
        )
    lines += [
        "",
        f"**Choice: {best_model}**: {reason}.",
        "",
        "Caveats: **each case ran once per model**, and model output varies between runs, so a "
        "difference of one or two cases between models is not meaningful. 22 cases is a small "
        "sample. The checks test rules (tools, numbers, budget, safety, language), not the style "
        "or helpfulness of the written answer.",
    ]
    return "\n".join(lines)


def main() -> int:
    cases = load_cases()
    expected_tools = {c.id: list(c.expected_tools) for c in cases}
    runs = load_runs()
    if not runs:
        print("no full runs in eval/results", file=sys.stderr)
        return 1

    overall = [
        (f"{model} · {prompt}", metrics(r, expected_tools))
        for (model, prompt), r in sorted(runs.items())
    ]
    by_language = {
        language: [
            (
                f"{model} · {prompt}",
                metrics([x for x in r if x["language"] == language], expected_tools),
            )
            for (model, prompt), r in sorted(runs.items())
        ]
        for language in ("az", "en")
    }
    by_category: dict[str, dict[str, str]] = defaultdict(dict)
    for (model, prompt), records in sorted(runs.items()):
        for record in records:
            cell = by_category[record["category"]].setdefault(f"{model} · {prompt}", "")
            by_category[record["category"]][f"{model} · {prompt}"] = cell + (
                "✓" if record["passed"] else "✗"
            )
    labels = [label for label, _ in overall]
    category_lines = ["| Category | " + " | ".join(labels) + " |", "|---|" + "---|" * len(labels)]
    for category, cells in by_category.items():
        category_lines.append(
            f"| {category} | " + " | ".join(cells.get(label, "") for label in labels) + " |"
        )

    chart(overall)
    sources = "\n".join(
        f"- {model} · {prompt}: `{records[0]['run_id']}.jsonl`, commit {commit_label(records)}"
        for (model, prompt), records in sorted(runs.items())
    ) + commit_warning(runs)
    REPORT.write_text(
        TEMPLATE.format(
            overall=table(overall),
            az=table(by_language["az"]),
            en=table(by_language["en"]),
            categories="\n".join(category_lines),
            failures=failures(runs),
            known=known_failures(runs),
            sources=sources,
            choice=model_choice(runs, expected_tools),
            case_count=len(cases),
            az_count=sum(c.language == "az" for c in cases),
            en_count=sum(c.language == "en" for c in cases),
        ),
        encoding="utf-8",
    )
    print(f"wrote {REPORT} and {CHART}")
    return 0


TEMPLATE = """# Evaluation report

Generated by `python eval/report.py` from `eval/results/*.jsonl` ({case_count} cases in
`eval/test_cases.yaml`: {az_count} Azerbaijani, {en_count} English). For each model and prompt
version the latest full run is used.
Interactive chart: [evaluation_chart.html](evaluation_chart.html).

**Coverage:** the {case_count} cases plan trips only in Baku, Gabala and Sheki. The 11 cities
added later (Ganja, Shamakhi, Quba, Qusar, Zaqatala, Ismayilli, Sumgait, Mingachevir, Naftalan,
Goygol, Nakhchivan) are **smoke-tested only**: one request per city with one model (gpt-6-luna), see
`docs/PROGRESS.md`. The numbers below say nothing about them.

## Metrics

- **Success**: cases where every automatic check passed (checks per case in `eval/test_cases.yaml`).
- **Tool selection**: cases with expected tools where those tools were called in the expected order
  (other calls in between are allowed).
- **Parameters**: share of the model's own tool calls (get_weather, search_places, distance) that
  ran without a tool error, i.e. with valid arguments.
- **Tool-call errors**: number of those calls that failed (for example an unknown city).
- **Invented place_ids**: cases whose final plan contained a place_id that search_places never
  returned (the graph rejects these, so this should be 0).
- **Avg steps**: graph nodes per case. **Latency**: wall time per case. **Cost / task**: provider
  list prices from `eval/prices.yaml` (input + output tokens).

## All cases

{overall}

## Azerbaijani cases

{az}

## English cases

{en}

## Results by category (one mark per case)

{categories}

## Failed cases

{failures}

The full answer, tool calls and per-check results of every case are in the JSONL files. Failures
that came from bugs in our code (found by earlier runs and fixed) and the prompt v1 → v2 change are
explained in [prompt_changelog.md](prompt_changelog.md).

## Known failure cases

{known}

## Fixed before the final run

The previous full run (commit 550dd12, 2026-12-03, prompt v2) gave claude-sonnet-5-5 22/22,
gpt-6-luna 22/22 and qwen3-235b **18/22**. All four Qwen failures came from the agent code, not
the prompt. Two cases (`multi_az_baku_museums`, `tight_en_baku_luxury`) hit the token limit:
the planner made 6-12 `distance` calls and used 62-68k tokens, although code measures every
distance itself. **R10** removed `distance` from the planner's tools (it stays in the MCP server
and the tool schemas). **R11**: if the token limit is reached after the cost and budget check,
`final` now writes the answer in code (hotel, places per day, total, verdict, estimates note, a
line that the text was shortened) instead of stopping with no plan. Two day-change cases
(`daychange_az_baku_approve`, `daychange_en_sheki_approve`) failed because the model picked
places from other days twice ("place_ids [34] appear more than once in the trip"). **R12**
removes the other days' places from the candidates in code before the prompt is built, and a
failed day change is shown to the user as a warning. On the frozen commit (d40ec20) Qwen
passed all four of these cases, with 0 `distance` calls and 16-18k input tokens: **18/22 →
21/22**; Claude and Luna stayed at 22/22. The one remaining Qwen failure is a different case
(see above). No run reached the token limit, so the R11 answer was not needed; unit tests
cover it.

## Final model choice

{choice}

## Sources

{sources}
"""


if __name__ == "__main__":
    sys.exit(main())
