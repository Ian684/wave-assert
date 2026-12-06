"""Built-in bus protocol assertion suites (Valid-Ready, APB3, AXI4-Lite)."""

from __future__ import annotations

from .engine import AssertionFailure, AssertionResult, AssertionRule, _active_cycles, evaluate_assertions
from .vcd import CycleSample, VcdTrace, render_ascii_waveform, resolve_signal

VALID_PROTOCOLS = ("handshake", "apb", "axil")


def _build_handshake_rules(
    valid: str,
    ready: str,
    payload: list[str],
) -> list[AssertionRule]:
    rules = [
        AssertionRule(
            name="handshake_no_xz_control",
            kind="no_x",
            signals=(valid, ready),
        ),
        AssertionRule(
            name="valid_stable_until_ready",
            kind="stable_until",
            signals=(valid, *payload),
            hold_expr=f"{valid} == 1 and {ready} == 0",
            release_expr=f"{ready} == 1",
        ),
    ]
    return rules


def _build_apb_rules(
    psel: str,
    penable: str,
    pwrite: str,
    pready: str,
    paddr: str,
    pwdata: str,
) -> list[AssertionRule]:
    return [
        AssertionRule(
            name="apb_no_xz_control",
            kind="no_x",
            signals=(psel, penable, pwrite, pready),
        ),
        AssertionRule(
            name="apb_penable_requires_psel",
            kind="always",
            expr=f"(not {penable}) or {psel}",
        ),
        AssertionRule(
            name="apb_setup_to_access",
            kind="implies_next",
            trigger=f"{psel} == 1 and {penable} == 0",
            response=f"{psel} == 1 and {penable} == 1",
            min_cycles=1,
            max_cycles=1,
        ),
        AssertionRule(
            name="apb_access_stable_until_pready",
            kind="stable_until",
            signals=(psel, pwrite, paddr, pwdata),
            hold_expr=f"{psel} == 1 and {penable} == 1 and {pready} == 0",
            release_expr=f"{pready} == 1",
        ),
    ]


def _check_axil_responses(
    trace: VcdTrace,
    samples: list[CycleSample],
    clk_name: str,
    reset_expr: str | None,
    sigs: dict[str, str],
) -> list[AssertionResult]:
    """Check AXI4-Lite outstanding write/read response ordering (no spurious BVALID/RVALID)."""
    active = _active_cycles(trace, samples, reset_expr)
    awv = resolve_signal(trace, sigs["awvalid"])
    awr = resolve_signal(trace, sigs["awready"])
    wv = resolve_signal(trace, sigs["wvalid"])
    wr = resolve_signal(trace, sigs["wready"])
    bv = resolve_signal(trace, sigs["bvalid"])
    br = resolve_signal(trace, sigs["bready"])
    arv = resolve_signal(trace, sigs["arvalid"])
    arr = resolve_signal(trace, sigs["arready"])
    rv = resolve_signal(trace, sigs["rvalid"])
    rr = resolve_signal(trace, sigs["rready"])

    aw_pending = 0
    w_pending = 0
    ar_pending = 0
    b_fails = 0
    r_fails = 0
    b_triggers = 0
    r_triggers = 0
    b_fail_obj: AssertionFailure | None = None
    r_fail_obj: AssertionFailure | None = None

    watch_wr = [clk_name, sigs["awvalid"], sigs["awready"], sigs["wvalid"], sigs["wready"], sigs["bvalid"], sigs["bready"]]
    watch_rd = [clk_name, sigs["arvalid"], sigs["arready"], sigs["rvalid"], sigs["rready"]]

    for idx, sp in enumerate(active):
        v = sp.values
        if v.get(bv) == "1":
            b_triggers += 1
            if aw_pending <= 0 or w_pending <= 0:
                b_fails += 1
                if b_fail_obj is None:
                    b_fail_obj = AssertionFailure(
                        sp.cycle,
                        sp.time,
                        "BVALID asserted without prior AW + W handshakes",
                        tuple(render_ascii_waveform(trace, active, watch_wr, idx)),
                    )
        if v.get(rv) == "1":
            r_triggers += 1
            if ar_pending <= 0:
                r_fails += 1
                if r_fail_obj is None:
                    r_fail_obj = AssertionFailure(
                        sp.cycle,
                        sp.time,
                        "RVALID asserted without prior AR handshake",
                        tuple(render_ascii_waveform(trace, active, watch_rd, idx)),
                    )

        if v.get(awv) == "1" and v.get(awr) == "1":
            aw_pending += 1
        if v.get(wv) == "1" and v.get(wr) == "1":
            w_pending += 1
        if v.get(bv) == "1" and v.get(br) == "1":
            aw_pending = max(0, aw_pending - 1)
            w_pending = max(0, w_pending - 1)
        if v.get(arv) == "1" and v.get(arr) == "1":
            ar_pending += 1
        if v.get(rv) == "1" and v.get(rr) == "1":
            ar_pending = max(0, ar_pending - 1)

    return [
        AssertionResult(
            name="axil_bvalid_requires_aw_and_w",
            kind="protocol",
            passed=(b_fails == 0),
            triggers=b_triggers,
            passes=b_triggers - b_fails,
            fails=b_fails,
            vacuous=(b_triggers == 0),
            failure=b_fail_obj,
        ),
        AssertionResult(
            name="axil_rvalid_requires_ar",
            kind="protocol",
            passed=(r_fails == 0),
            triggers=r_triggers,
            passes=r_triggers - r_fails,
            fails=r_fails,
            vacuous=(r_triggers == 0),
            failure=r_fail_obj,
        ),
    ]


def run_protocol_suite(
    trace: VcdTrace,
    samples: list[CycleSample],
    protocol: str,
    clk_name: str,
    reset_expr: str | None = None,
    sig_overrides: dict[str, str] | None = None,
) -> list[AssertionResult]:
    """Run built-in protocol assertions for handshake, apb, or axil."""
    ov = sig_overrides or {}
    if protocol == "handshake":
        valid = ov.get("valid", "valid")
        ready = ov.get("ready", "ready")
        payload = [p.strip() for p in ov.get("payload", "data").split(",") if p.strip()]
        rules = _build_handshake_rules(valid, ready, payload)
        return evaluate_assertions(trace, samples, rules, clk_name, reset_expr=reset_expr)

    if protocol == "apb":
        rules = _build_apb_rules(
            psel=ov.get("psel", "psel"),
            penable=ov.get("penable", "penable"),
            pwrite=ov.get("pwrite", "pwrite"),
            pready=ov.get("pready", "pready"),
            paddr=ov.get("paddr", "paddr"),
            pwdata=ov.get("pwdata", "pwdata"),
        )
        return evaluate_assertions(trace, samples, rules, clk_name, reset_expr=reset_expr)

    if protocol == "axil":
        sigs = {
            "awvalid": ov.get("awvalid", "s_axi_awvalid"),
            "awready": ov.get("awready", "s_axi_awready"),
            "awaddr": ov.get("awaddr", "s_axi_awaddr"),
            "wvalid": ov.get("wvalid", "s_axi_wvalid"),
            "wready": ov.get("wready", "s_axi_wready"),
            "wdata": ov.get("wdata", "s_axi_wdata"),
            "bvalid": ov.get("bvalid", "s_axi_bvalid"),
            "bready": ov.get("bready", "s_axi_bready"),
            "arvalid": ov.get("arvalid", "s_axi_arvalid"),
            "arready": ov.get("arready", "s_axi_arready"),
            "araddr": ov.get("araddr", "s_axi_araddr"),
            "rvalid": ov.get("rvalid", "s_axi_rvalid"),
            "rready": ov.get("rready", "s_axi_rready"),
        }
        rules = [
            AssertionRule(
                name="axil_no_xz_valid_ready",
                kind="no_x",
                signals=(
                    sigs["awvalid"],
                    sigs["awready"],
                    sigs["wvalid"],
                    sigs["wready"],
                    sigs["bvalid"],
                    sigs["arvalid"],
                    sigs["arready"],
                    sigs["rvalid"],
                ),
            ),
            AssertionRule(
                name="axil_aw_stable_until_ready",
                kind="stable_until",
                signals=(sigs["awvalid"], sigs["awaddr"]),
                hold_expr=f"{sigs['awvalid']} == 1 and {sigs['awready']} == 0",
                release_expr=f"{sigs['awready']} == 1",
            ),
            AssertionRule(
                name="axil_w_stable_until_ready",
                kind="stable_until",
                signals=(sigs["wvalid"], sigs["wdata"]),
                hold_expr=f"{sigs['wvalid']} == 1 and {sigs['wready']} == 0",
                release_expr=f"{sigs['wready']} == 1",
            ),
            AssertionRule(
                name="axil_ar_stable_until_ready",
                kind="stable_until",
                signals=(sigs["arvalid"], sigs["araddr"]),
                hold_expr=f"{sigs['arvalid']} == 1 and {sigs['arready']} == 0",
                release_expr=f"{sigs['arready']} == 1",
            ),
        ]
        res = evaluate_assertions(trace, samples, rules, clk_name, reset_expr=reset_expr)
        res.extend(_check_axil_responses(trace, samples, clk_name, reset_expr, sigs))
        return res

    raise ValueError(f"Unsupported protocol {protocol!r}; expected one of {VALID_PROTOCOLS}")
