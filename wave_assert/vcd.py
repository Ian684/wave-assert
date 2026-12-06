"""IEEE 1364 VCD parser, synchronous clock sampler, and ASCII waveform renderer."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


class VcdError(ValueError):
    """Raised when a VCD file is malformed or missing required signals."""


@dataclass(frozen=True)
class VcdVar:
    var_type: str
    width: int
    vid: str
    full_name: str
    leaf_name: str


@dataclass(frozen=True)
class CycleSample:
    cycle: int
    time: int
    values: dict[str, str]  # full_name -> bitstring ('0','1','x','z'...)


@dataclass(frozen=True)
class VcdTrace:
    timescale: str
    vars_by_id: dict[str, list[VcdVar]]
    name_map: dict[str, str]  # full_name or unique leaf_name -> full_name
    widths: dict[str, int]  # full_name -> width
    snapshots: tuple[tuple[int, dict[str, str]], ...]  # (time, full_name->bits)


def _normalize_bits(raw_bits: str, width: int) -> str:
    b = raw_bits.lower()
    if len(b) >= width:
        return b[-width:]
    pad_char = b[0] if b and b[0] in ("x", "z") else "0"
    return (pad_char * (width - len(b))) + b


def parse_vcd(text: str) -> VcdTrace:
    """Parse IEEE 1364 VCD text into time-ordered signal snapshots."""
    lines = text.splitlines()
    timescale = "1ns"
    scope_stack: list[str] = []
    vars_by_id: dict[str, list[VcdVar]] = {}
    widths: dict[str, int] = {}
    leaf_counts: dict[str, int] = {}
    leaf_to_full: dict[str, str] = {}

    i = 0
    n = len(lines)
    # Header parsing until $enddefinitions
    header_done = False
    while i < n:
        line = lines[i].strip()
        i += 1
        if not line:
            continue
        if line.startswith("$timescale"):
            parts = line.split()
            if len(parts) >= 2 and parts[1] != "$end":
                timescale = parts[1]
            elif i < n and not lines[i].strip().startswith("$end"):
                timescale = lines[i].strip()
        elif line.startswith("$scope"):
            parts = line.split()
            if len(parts) >= 3:
                scope_stack.append(parts[2])
        elif line.startswith("$upscope"):
            if scope_stack:
                scope_stack.pop()
        elif line.startswith("$var"):
            # $var <type> <size> <id> <name> [<slice>] $end
            parts = line.split()
            if len(parts) >= 5:
                vtype = parts[1]
                width = int(parts[2])
                vid = parts[3]
                raw_name = parts[4]
                # Strip slice suffix if separate or attached
                leaf = raw_name.split("[", 1)[0]
                full = ".".join([*scope_stack, leaf]) if scope_stack else leaf
                var = VcdVar(vtype, width, vid, full, leaf)
                vars_by_id.setdefault(vid, []).append(var)
                widths[full] = width
                leaf_counts[leaf] = leaf_counts.get(leaf, 0) + 1
                leaf_to_full[leaf] = full
        elif "$enddefinitions" in line:
            header_done = True
            break

    if not header_done or not vars_by_id:
        raise VcdError("Invalid VCD: missing $enddefinitions or $var declarations")

    name_map: dict[str, str] = {full: full for full in widths}
    for leaf, count in leaf_counts.items():
        if count == 1 and leaf not in name_map:
            name_map[leaf] = leaf_to_full[leaf]

    # Value-change parsing
    current: dict[str, str] = {full: "x" * w for full, w in widths.items()}
    snapshots: list[tuple[int, dict[str, str]]] = []
    cur_time = 0
    saw_time = False

    def _apply_change(vid: str, raw_val: str) -> None:
        for var in vars_by_id.get(vid, ()):
            current[var.full_name] = _normalize_bits(raw_val, var.width)

    while i < n:
        line = lines[i].strip()
        i += 1
        if not line:
            continue
        if line.startswith("$"):
            # Skip $dumpvars / $end / $comment ... $end
            if line.startswith("$comment"):
                while i < n and "$end" not in lines[i]:
                    i += 1
                i += 1
            continue
        if line.startswith("#"):
            if saw_time:
                snapshots.append((cur_time, dict(current)))
            cur_time = int(line[1:].strip())
            saw_time = True
            continue
        if line[0] in ("0", "1", "x", "X", "z", "Z"):
            _apply_change(line[1:].strip(), line[0])
            continue
        if line[0] in ("b", "B", "r", "R"):
            parts = line[1:].split(None, 1)
            if len(parts) == 2:
                _apply_change(parts[1].strip(), parts[0])
            continue

    if saw_time or snapshots:
        snapshots.append((cur_time, dict(current)))

    if not snapshots:
        raise VcdError("VCD contains no value-change timestamps")

    return VcdTrace(
        timescale=timescale,
        vars_by_id=vars_by_id,
        name_map=name_map,
        widths=widths,
        snapshots=tuple(snapshots),
    )


def load_vcd(path: Path) -> VcdTrace:
    if not path.exists() or path.is_dir():
        raise VcdError(f"VCD file not found: {path}")
    return parse_vcd(path.read_text(encoding="utf-8", errors="replace"))


def resolve_signal(trace: VcdTrace, sig: str) -> str:
    if sig in trace.name_map:
        return trace.name_map[sig]
    # Also allow dotted suffix match if unambiguous
    matches = [full for full in trace.widths if full.endswith(f".{sig}")]
    if len(matches) == 1:
        return matches[0]
    raise VcdError(f"Signal {sig!r} not found (or ambiguous) in VCD")


def sample_on_clock(
    trace: VcdTrace,
    clk_signal: str,
    edge: str = "posedge",
) -> list[CycleSample]:
    """Sample pre-edge signal snapshots at every rising or falling edge of clk_signal."""
    clk_full = resolve_signal(trace, clk_signal)
    if trace.widths[clk_full] != 1:
        raise VcdError(f"Clock signal {clk_signal!r} must be 1-bit")
    if edge not in ("posedge", "negedge"):
        raise VcdError(f"edge must be 'posedge' or 'negedge', got {edge!r}")

    samples: list[CycleSample] = []
    prev_vals: dict[str, str] | None = None
    cycle = 0

    for ts, snap in trace.snapshots:
        clk_now = snap.get(clk_full, "x")
        if prev_vals is not None:
            clk_prev = prev_vals.get(clk_full, "x")
            hit = (
                (edge == "posedge" and clk_prev == "0" and clk_now == "1")
                or (edge == "negedge" and clk_prev == "1" and clk_now == "0")
            )
            if hit:
                # Sample pre-edge values (IEEE 1800 Preponed region)
                samples.append(CycleSample(cycle=cycle, time=ts, values=prev_vals))
                cycle += 1
        prev_vals = snap

    if not samples:
        raise VcdError(f"No {edge} transitions observed on clock {clk_signal!r}")
    return samples


def _fmt_wave_val(bits: str) -> str:
    if any(c in bits for c in ("x", "z")):
        return "X" if "x" in bits else "Z"
    if len(bits) == 1:
        return bits
    return f"0x{int(bits, 2):X}"


def render_ascii_waveform(
    trace: VcdTrace,
    samples: list[CycleSample],
    signals: list[str],
    center_idx: int,
    radius: int = 2,
) -> list[str]:
    """Render a compact ASCII cycle-by-cycle waveform window around center_idx."""
    lo = max(0, center_idx - radius)
    hi = min(len(samples) - 1, center_idx + radius)
    window = samples[lo : hi + 1]
    if not window:
        return []

    center_cycle = samples[center_idx].cycle
    resolved: list[tuple[str, str]] = []
    seen_full: set[str] = set()
    for s in signals:
        try:
            full = resolve_signal(trace, s)
            if full not in seen_full:
                seen_full.add(full)
                resolved.append((s, full))
        except VcdError:
            continue

    col_w = 8
    time_hdr = "  " + f"{'SIGNAL':<16}" + "".join(
        f"{('>' + str(sp.cycle) if sp.cycle == center_cycle else 'c' + str(sp.cycle)):>{col_w}}"
        for sp in window
    )
    ts_row = "  " + f"{'time(' + trace.timescale + ')':<16}" + "".join(
        f"{sp.time:>{col_w}}" for sp in window
    )
    lines = [time_hdr, ts_row, "  " + "-" * (16 + col_w * len(window))]

    for disp, full in resolved:
        cells: list[str] = []
        for sp in window:
            val_str = _fmt_wave_val(sp.values.get(full, "x"))
            cells.append(f"{val_str:>{col_w}}")
        lines.append(f"  {disp[:16]:<16}" + "".join(cells))
    return lines
