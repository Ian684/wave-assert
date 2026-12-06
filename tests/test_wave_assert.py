"""Unit tests for wave-assert."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from wave_assert.cli import main
from wave_assert.engine import evaluate_assertions, load_rules_json
from wave_assert.protocols import run_protocol_suite
from wave_assert.render import render_results
from wave_assert.vcd import VcdError, load_vcd, parse_vcd, sample_on_clock

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
CLEAN_VCD = EXAMPLES / "clean_handshake.vcd"
BUGGY_VCD = EXAMPLES / "buggy_handshake.vcd"
RULES_JSON = EXAMPLES / "rules.json"


def _make_vcd(header_vars: list[str], steps: list[tuple[int, list[str]]]) -> str:
    lines = ["$timescale 1ns $end", "$scope module top $end"]
    lines.extend(header_vars)
    lines.extend(["$upscope $end", "$enddefinitions $end"])
    for ts, changes in steps:
        lines.append(f"#{ts}")
        lines.extend(changes)
    return "\n".join(lines) + "\n"


class TemporalEngineTests(unittest.TestCase):
    def test_clean_vcd_passes_all_rules_and_handshake(self) -> None:
        trace = load_vcd(CLEAN_VCD)
        clk, rst, rules = load_rules_json(RULES_JSON)
        assert clk is not None
        samples = sample_on_clock(trace, clk)
        results = evaluate_assertions(trace, samples, rules, clk, reset_expr=rst)
        self.assertTrue(all(r.passed for r in results))
        self.assertFalse(any(r.vacuous for r in results))

        proto_res = run_protocol_suite(trace, samples, "handshake", clk, reset_expr=rst)
        self.assertTrue(all(r.passed for r in proto_res))

    def test_buggy_vcd_fails_with_counterexample_waveform(self) -> None:
        trace = load_vcd(BUGGY_VCD)
        clk, rst, rules = load_rules_json(RULES_JSON)
        assert clk is not None
        samples = sample_on_clock(trace, clk)
        results = evaluate_assertions(trace, samples, rules, clk, reset_expr=rst)
        by_name = {r.name: r for r in results}

        self.assertTrue(by_name["ctrl_no_xz"].passed)
        self.assertFalse(by_name["valid_data_stable_until_ready"].passed)
        self.assertFalse(by_name["req_ack_within_2_cycles"].passed)
        fail_obj = by_name["valid_data_stable_until_ready"].failure
        assert fail_obj is not None
        self.assertTrue(len(fail_obj.waveform) >= 4)

    def test_xz_detection_and_never_always(self) -> None:
        vcd_txt = _make_vcd(
            ["$var wire 1 ! clk $end", "$var wire 1 \" sig $end"],
            [
                (0, ["0!", "0\""]),
                (5, ["1!"]),
                (10, ["0!", "x\""]),
                (15, ["1!"]),
                (20, ["0!"]),
            ],
        )
        trace = parse_vcd(vcd_txt)
        samples = sample_on_clock(trace, "clk")
        with tempfile.TemporaryDirectory() as tmp:
            rp = Path(tmp) / "r.json"
            rp.write_text(
                json.dumps(
                    {
                        "clock": "clk",
                        "assertions": [
                            {"name": "no_x_sig", "kind": "no_x", "signals": ["sig"]},
                            {"name": "sig_zero", "kind": "always", "expr": "sig == 0"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            _, _, rules = load_rules_json(rp)
        res = evaluate_assertions(trace, samples, rules, "clk")
        self.assertFalse(res[0].passed)
        self.assertFalse(res[1].passed)


class ProtocolSuiteTests(unittest.TestCase):
    def test_apb_protocol_pass_and_fail(self) -> None:
        v_defs = [
            "$var wire 1 ! pclk $end",
            "$var wire 1 \" psel $end",
            "$var wire 1 # penable $end",
            "$var wire 1 $ pwrite $end",
            "$var wire 1 % pready $end",
            "$var reg 8 & paddr [7:0] $end",
            "$var reg 8 ' pwdata [7:0] $end",
        ]
        # Clean APB transfer: SETUP at c1 (#15), ACCESS at c2 (#25) with pready=1
        clean_vcd = _make_vcd(
            v_defs,
            [
                (0, ["0!", "0\"", "0#", "0$", "0%", "b00000000 &", "b00000000 '"]),
                (5, ["1!"]),
                (10, ["0!", "1\"", "0#", "1$", "b00000100 &", "b10101010 '"]),
                (15, ["1!"]),
                (20, ["0!", "1#", "1%"]),
                (25, ["1!"]),
                (30, ["0!", "0\"", "0#", "0%"]),
                (35, ["1!"]),
            ],
        )
        tr = parse_vcd(clean_vcd)
        smp = sample_on_clock(tr, "pclk")
        ov = {"psel": "psel", "penable": "penable", "pwrite": "pwrite", "pready": "pready", "paddr": "paddr", "pwdata": "pwdata"}
        res_ok = run_protocol_suite(tr, smp, "apb", "pclk", sig_overrides=ov)
        self.assertTrue(all(r.passed for r in res_ok))

        # Bad APB: penable high while psel=0
        bad_vcd = clean_vcd.replace("1\"", "0\"")
        tr_bad = parse_vcd(bad_vcd)
        smp_bad = sample_on_clock(tr_bad, "pclk")
        res_bad = run_protocol_suite(tr_bad, smp_bad, "apb", "pclk", sig_overrides=ov)
        self.assertFalse(all(r.passed for r in res_bad))

    def test_axil_spurious_bvalid_caught(self) -> None:
        v_defs = [
            "$var wire 1 ! aclk $end",
            "$var wire 1 \" s_axi_awvalid $end",
            "$var wire 1 # s_axi_awready $end",
            "$var reg 4 $ s_axi_awaddr [3:0] $end",
            "$var wire 1 % s_axi_wvalid $end",
            "$var wire 1 & s_axi_wready $end",
            "$var reg 8 ' s_axi_wdata [7:0] $end",
            "$var wire 1 ( s_axi_bvalid $end",
            "$var wire 1 ) s_axi_bready $end",
            "$var wire 1 * s_axi_arvalid $end",
            "$var wire 1 + s_axi_arready $end",
            "$var reg 4 , s_axi_araddr [3:0] $end",
            "$var wire 1 - s_axi_rvalid $end",
            "$var wire 1 . s_axi_rready $end",
        ]
        # Spurious bvalid=1 without aw/w handshake!
        vcd = _make_vcd(
            v_defs,
            [
                (0, ["0!", "0\"", "1#", "b0000 $", "0%", "1&", "b00000000 '", "1(", "1)", "0*", "1+", "b0000 ,", "0-", "1."]),
                (5, ["1!"]),
                (10, ["0!"]),
            ],
        )
        tr = parse_vcd(vcd)
        smp = sample_on_clock(tr, "aclk")
        res = run_protocol_suite(tr, smp, "axil", "aclk")
        by_name = {r.name: r for r in res}
        self.assertFalse(by_name["axil_bvalid_requires_aw_and_w"].passed)
        self.assertTrue(by_name["axil_rvalid_requires_ar"].passed)


class CliAndFormatTests(unittest.TestCase):
    def test_cli_check_protocol_inspect_and_formats(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc_ins = main(["inspect", str(CLEAN_VCD), "--clock", "clk"])
            rc_ok = main(["check", str(CLEAN_VCD), "--rules", str(RULES_JSON), "--strict"])
            rc_bad = main(["check", str(BUGGY_VCD), "--rules", str(RULES_JSON), "--strict"])
            rc_pro = main(["protocol", str(BUGGY_VCD), "--proto", "handshake", "--reset", "rst_n == 0", "--strict"])
            rc_md = main(["check", str(BUGGY_VCD), "--rules", str(RULES_JSON), "--format", "md"])
        self.assertEqual(rc_ins, 0)
        self.assertEqual(rc_ok, 0)
        self.assertEqual(rc_bad, 1)
        self.assertEqual(rc_pro, 1)
        self.assertEqual(rc_md, 0)
        self.assertIn("### Counterexample:", buf.getvalue())

        jbuf = io.StringIO()
        with redirect_stdout(jbuf):
            main(["check", str(BUGGY_VCD), "--rules", str(RULES_JSON), "--format", "json"])
        payload = json.loads(jbuf.getvalue())
        self.assertEqual(payload["failed"], 2)

        with self.assertRaises(VcdError):
            parse_vcd("not a vcd file")


if __name__ == "__main__":
    unittest.main()
