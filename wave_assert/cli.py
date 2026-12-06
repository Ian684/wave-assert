"""Command-line interface for wave-assert."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from .engine import evaluate_assertions, load_rules_json
from .protocols import VALID_PROTOCOLS, run_protocol_suite
from .render import VALID_FORMATS, render_results
from .vcd import VcdError, load_vcd, sample_on_clock


def _parse_map(items: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise VcdError(f"Expected key=signal mapping, got {item!r}")
        k, v = item.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wave-assert",
        description="Offline VCD temporal assertion (SVA-style) and bus protocol verifier.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_chk = sub.add_parser("check", help="Evaluate JSON temporal assertion rules on a VCD")
    p_chk.add_argument("vcd", type=Path, help="Path to .vcd file")
    p_chk.add_argument("--rules", required=True, type=Path, help="Path to JSON assertion rules")
    p_chk.add_argument("--clock", default=None, help="Override clock signal name")
    p_chk.add_argument("--reset", default=None, help="Override active-reset expression (e.g. 'rst_n == 0')")
    p_chk.add_argument("--format", dest="fmt", choices=VALID_FORMATS, default="text")
    p_chk.add_argument("--strict", action="store_true", help="Exit 1 if any assertion fails")
    p_chk.add_argument("--fail-on-vacuous", action="store_true", help="With --strict, fail on 0-trigger rules")

    p_pro = sub.add_parser("protocol", help="Run built-in bus protocol checker (handshake, apb, axil)")
    p_pro.add_argument("vcd", type=Path, help="Path to .vcd file")
    p_pro.add_argument("--proto", required=True, choices=VALID_PROTOCOLS)
    p_pro.add_argument("--clock", default="clk", help="Clock signal name (default: clk)")
    p_pro.add_argument("--reset", default=None, help="Active-reset expression (e.g. 'rst_n == 0')")
    p_pro.add_argument("--map", nargs="*", default=[], help="Signal overrides like valid=tx_valid ready=tx_ready")
    p_pro.add_argument("--format", dest="fmt", choices=VALID_FORMATS, default="text")
    p_pro.add_argument("--strict", action="store_true", help="Exit 1 if any protocol check fails")

    p_ins = sub.add_parser("inspect", help="List signals, bit-widths, and clock cycle count in a VCD")
    p_ins.add_argument("vcd", type=Path, help="Path to .vcd file")
    p_ins.add_argument("--clock", default=None, help="Optional clock to count edges")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        trace = load_vcd(args.vcd)

        if args.command == "inspect":
            print(f"VCD: {args.vcd} | timescale={trace.timescale} | signals={len(trace.widths)} | timestamps={len(trace.snapshots)}")
            for full, w in sorted(trace.widths.items()):
                print(f"  [{w:>2}b] {full}")
            if args.clock:
                samples = sample_on_clock(trace, args.clock)
                print(f"Clock '{args.clock}': {len(samples)} rising edge(s)")
            return 0

        if args.command == "check":
            rule_clk, rule_rst, rules = load_rules_json(args.rules)
            clk = args.clock or rule_clk or "clk"
            rst = args.reset if args.reset is not None else rule_rst
            samples = sample_on_clock(trace, clk)
            results = evaluate_assertions(trace, samples, rules, clk, reset_expr=rst)
            print(render_results(results, str(args.vcd), clk, len(samples), fmt=args.fmt))
            if args.strict:
                if any(not r.passed for r in results):
                    return 1
                if args.fail_on_vacuous and any(r.vacuous for r in results):
                    return 1
            return 0

        if args.command == "protocol":
            overrides = _parse_map(args.map)
            samples = sample_on_clock(trace, args.clock)
            results = run_protocol_suite(
                trace,
                samples,
                protocol=args.proto,
                clk_name=args.clock,
                reset_expr=args.reset,
                sig_overrides=overrides,
            )
            print(render_results(results, str(args.vcd), args.clock, len(samples), fmt=args.fmt))
            if args.strict and any(not r.passed for r in results):
                return 1
            return 0
    except (VcdError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 0
