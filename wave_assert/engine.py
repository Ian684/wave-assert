"""Temporal assertion engine (SVA-style) with coverage and counterexamples."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .expr import eval_expr, extract_referenced_signals, has_xz
from .vcd import CycleSample, VcdError, VcdTrace, render_ascii_waveform, resolve_signal


@dataclass(frozen=True)
class AssertionRule:
    name: str
    kind: str  # "always" | "never" | "no_x" | "implies_next" | "stable_until"
    expr: str = ""
    trigger: str = ""
    response: str = ""
    min_cycles: int = 1
    max_cycles: int = 4
    signals: tuple[str, ...] = ()
    hold_expr: str = ""
    release_expr: str = ""


@dataclass(frozen=True)
class AssertionFailure:
    cycle: int
    time: int
    reason: str
    waveform: tuple[str, ...]


@dataclass(frozen=True)
class AssertionResult:
    name: str
    kind: str
    passed: bool
    triggers: int
    passes: int
    fails: int
    vacuous: bool
    failure: AssertionFailure | None


def load_rules_json(path: Path) -> tuple[str | None, str | None, list[AssertionRule]]:
    """Load assertion rules from JSON spec, returning (clock, reset_expr, rules)."""
    if not path.exists():
        raise VcdError(f"Rules file not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    clk = data.get("clock")
    reset_expr = data.get("reset_active_when")
    raw_rules = data.get("assertions", [])
    if not isinstance(raw_rules, list) or not raw_rules:
        raise VcdError("Rules JSON must contain a non-empty 'assertions' list")

    rules: list[AssertionRule] = []
    for idx, item in enumerate(raw_rules):
        name = item.get("name", f"rule_{idx}")
        kind = item.get("kind", "")
        if kind not in ("always", "never", "no_x", "implies_next", "stable_until"):
            raise VcdError(f"Unsupported assertion kind {kind!r} in {name!r}")
        rules.append(
            AssertionRule(
                name=name,
                kind=kind,
                expr=item.get("expr", ""),
                trigger=item.get("trigger", ""),
                response=item.get("response", ""),
                min_cycles=int(item.get("min_cycles", 1)),
                max_cycles=int(item.get("max_cycles", 4)),
                signals=tuple(item.get("signals", ())),
                hold_expr=item.get("hold", ""),
                release_expr=item.get("release", ""),
            )
        )
    return clk, reset_expr, rules


def _active_cycles(
    trace: VcdTrace,
    samples: list[CycleSample],
    reset_expr: str | None,
) -> list[CycleSample]:
    if not reset_expr:
        return samples
    active: list[CycleSample] = []
    for sp in samples:
        rst_val = eval_expr(reset_expr, trace, sp.values)
        if rst_val is True or (isinstance(rst_val, int) and rst_val != 0):
            continue
        active.append(sp)
    return active


def evaluate_assertions(
    trace: VcdTrace,
    samples: list[CycleSample],
    rules: list[AssertionRule],
    clk_name: str,
    reset_expr: str | None = None,
) -> list[AssertionResult]:
    """Run all temporal assertions over sampled VCD cycles."""
    active = _active_cycles(trace, samples, reset_expr)
    results: list[AssertionResult] = []

    for rule in rules:
        triggers = 0
        passes = 0
        fails = 0
        first_fail: AssertionFailure | None = None

        if rule.kind in ("always", "never"):
            sigs = [clk_name] + extract_referenced_signals(rule.expr, trace)
            for idx, sp in enumerate(active):
                triggers += 1
                val = eval_expr(rule.expr, trace, sp.values)
                ok = (val is not None and bool(val)) if rule.kind == "always" else (val is not None and not bool(val))
                if ok:
                    passes += 1
                else:
                    fails += 1
                    if first_fail is None:
                        reason = (
                            f"Expression '{rule.expr}' evaluated to {val}"
                            if rule.kind == "always"
                            else f"Forbidden condition '{rule.expr}' occurred"
                        )
                        first_fail = AssertionFailure(
                            cycle=sp.cycle,
                            time=sp.time,
                            reason=reason,
                            waveform=tuple(render_ascii_waveform(trace, active, sigs, idx)),
                        )

        elif rule.kind == "no_x":
            resolved = [(s, resolve_signal(trace, s)) for s in rule.signals]
            sigs = [clk_name] + list(rule.signals)
            for idx, sp in enumerate(active):
                triggers += 1
                bad = [s for s, full in resolved if has_xz(sp.values.get(full, "x"))]
                if not bad:
                    passes += 1
                else:
                    fails += 1
                    if first_fail is None:
                        first_fail = AssertionFailure(
                            cycle=sp.cycle,
                            time=sp.time,
                            reason=f"X/Z detected on {', '.join(bad)}",
                            waveform=tuple(render_ascii_waveform(trace, active, sigs, idx)),
                        )

        elif rule.kind == "implies_next":
            sigs = [clk_name] + list(
                dict.fromkeys(
                    extract_referenced_signals(rule.trigger, trace)
                    + extract_referenced_signals(rule.response, trace)
                )
            )
            n_act = len(active)
            for idx, sp in enumerate(active):
                trig_v = eval_expr(rule.trigger, trace, sp.values)
                if not (trig_v is not None and bool(trig_v)):
                    continue
                triggers += 1
                matched = False
                lo = idx + rule.min_cycles
                hi = min(n_act - 1, idx + rule.max_cycles)
                for j in range(lo, hi + 1):
                    resp_v = eval_expr(rule.response, trace, active[j].values)
                    if resp_v is not None and bool(resp_v):
                        matched = True
                        break
                if matched:
                    passes += 1
                else:
                    fails += 1
                    if first_fail is None:
                        fail_idx = min(n_act - 1, idx + rule.max_cycles)
                        first_fail = AssertionFailure(
                            cycle=sp.cycle,
                            time=sp.time,
                            reason=(
                                f"'{rule.trigger}' fired at c{sp.cycle}, but '{rule.response}' "
                                f"did not hold within ##[{rule.min_cycles}:{rule.max_cycles}] cycles"
                            ),
                            waveform=tuple(render_ascii_waveform(trace, active, sigs, fail_idx, radius=3)),
                        )

        elif rule.kind == "stable_until":
            resolved_sigs = [(s, resolve_signal(trace, s)) for s in rule.signals]
            sigs = list(
                dict.fromkeys(
                    [clk_name]
                    + list(rule.signals)
                    + extract_referenced_signals(rule.hold_expr, trace)
                    + extract_referenced_signals(rule.release_expr, trace)
                )
            )
            holding = False
            saved: dict[str, str] = {}
            for idx, sp in enumerate(active):
                hold_v = bool(eval_expr(rule.hold_expr, trace, sp.values) or False)
                rel_v = bool(eval_expr(rule.release_expr, trace, sp.values) or False)
                if holding:
                    triggers += 1
                    changed = [
                        s for s, full in resolved_sigs if sp.values.get(full) != saved.get(full)
                    ]
                    if changed:
                        fails += 1
                        if first_fail is None:
                            first_fail = AssertionFailure(
                                cycle=sp.cycle,
                                time=sp.time,
                                reason=(
                                    f"Signal(s) {', '.join(changed)} mutated before release '{rule.release_expr}'"
                                ),
                                waveform=tuple(render_ascii_waveform(trace, active, sigs, idx)),
                            )
                    else:
                        passes += 1
                if rel_v:
                    holding = False
                    saved = {}
                elif hold_v and not holding:
                    holding = True
                    saved = {full: sp.values.get(full, "") for _, full in resolved_sigs}

        vacuous = triggers == 0
        results.append(
            AssertionResult(
                name=rule.name,
                kind=rule.kind,
                passed=(fails == 0),
                triggers=triggers,
                passes=passes,
                fails=fails,
                vacuous=vacuous,
                failure=first_fail,
            )
        )
    return results
