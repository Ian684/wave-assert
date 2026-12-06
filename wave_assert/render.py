"""Output formatters (text, json, md) for wave-assert."""

from __future__ import annotations

import json

from .engine import AssertionResult

VALID_FORMATS = ("text", "json", "md")


def render_results(
    results: list[AssertionResult],
    target: str,
    clk: str,
    total_cycles: int,
    fmt: str = "text",
) -> str:
    if fmt not in VALID_FORMATS:
        raise ValueError(f"Unsupported format {fmt!r}; expected one of {VALID_FORMATS}")

    passed_cnt = sum(1 for r in results if r.passed)
    failed_cnt = len(results) - passed_cnt

    if fmt == "json":
        payload = {
            "file": target,
            "clock": clk,
            "cycles_sampled": total_cycles,
            "assertion_count": len(results),
            "passed": passed_cnt,
            "failed": failed_cnt,
            "results": [
                {
                    "name": r.name,
                    "kind": r.kind,
                    "passed": r.passed,
                    "triggers": r.triggers,
                    "passes": r.passes,
                    "fails": r.fails,
                    "vacuous": r.vacuous,
                    "failure": (
                        {
                            "cycle": r.failure.cycle,
                            "time": r.failure.time,
                            "reason": r.failure.reason,
                            "waveform": list(r.failure.waveform),
                        }
                        if r.failure
                        else None
                    ),
                }
                for r in results
            ],
        }
        return json.dumps(payload, indent=2)

    if fmt == "md":
        verdict = "PASS" if failed_cnt == 0 else f"FAIL ({failed_cnt} failed)"
        lines = [
            f"# Waveform Assertion Report (`{verdict}`)",
            "",
            f"- **VCD**: `{target}` (`{total_cycles}` cycles on `{clk}`)",
            f"- **Assertions**: {passed_cnt}/{len(results)} passed",
            "",
            "| Assertion | Kind | Status | Triggers | Passes | Fails |",
            "| --- | --- | --- | ---: | ---: | ---: |",
        ]
        for r in results:
            st = "PASS" if r.passed else "FAIL"
            if r.vacuous:
                st = "VACUOUS"
            lines.append(
                f"| `{r.name}` | `{r.kind}` | `{st}` | {r.triggers} | {r.passes} | {r.fails} |"
            )
        for r in results:
            if r.failure:
                lines.extend(
                    [
                        "",
                        f"### Counterexample: `{r.name}` (cycle {r.failure.cycle}, time {r.failure.time})",
                        "",
                        f"> {r.failure.reason}",
                        "",
                        "```text",
                        *r.failure.waveform,
                        "```",
                    ]
                )
        return "\n".join(lines)

    status = "ALL PASSED" if failed_cnt == 0 else f"{failed_cnt} FAILED"
    lines = [
        f"Wave Assert [{target}] — Clock: {clk} ({total_cycles} cycles) — Status: {status}",
        "",
        f"  {'ASSERTION':<30} {'KIND':<13} {'STATUS':<8} {'TRIG':>5} {'PASS':>5} {'FAIL':>5}",
        "  " + "-" * 72,
    ]
    for r in results:
        st = "VACUOUS" if r.vacuous else ("PASS" if r.passed else "FAIL")
        lines.append(
            f"  {r.name[:30]:<30} {r.kind:<13} {st:<8} {r.triggers:>5} {r.passes:>5} {r.fails:>5}"
        )

    for r in results:
        if r.failure:
            lines.extend(
                [
                    "",
                    f"  [FAIL] {r.name} @cycle={r.failure.cycle} (t={r.failure.time}): {r.failure.reason}",
                    *r.failure.waveform,
                ]
            )
    return "\n".join(lines)
