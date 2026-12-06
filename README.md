<!-- banner:start -->
<p align="center"><img src="docs/images/banner.png" alt="wave-assert" width="100%"></p>
<!-- banner:end -->

# wave-assert

`wave-assert` is a zero-dependency Python verification engine for digital simulation waveforms (`.vcd`). Because open-source simulators like `iverilog` lack full SystemVerilog Assertions (SVA) and commercial VIP checkers, `wave-assert` evaluates temporal assertions (`always`, `never`, `no_x`, bounded `implies_next`, `stable_until`) and built-in **Valid-Ready**, **AMBA APB3**, and **AXI4-Lite** bus protocol suites directly on IEEE 1364 VCD dumps—complete with cycle-exact ASCII counterexample waveforms and trigger/pass/vacuous coverage.

## At a glance

![wave-assert terminal demo](docs/images/demo.gif)

### Quick start

```sh
git clone https://github.com/Ian684/wave-assert.git
cd wave-assert

# 1. Inspect signals and clock edge count in a VCD file
python -m wave_assert inspect examples/clean_handshake.vcd --clock clk

# 2. Evaluate declarative SVA-style rules (exit 1 on failure with --strict)
python -m wave_assert check examples/clean_handshake.vcd --rules examples/rules.json --strict
python -m wave_assert check examples/buggy_handshake.vcd --rules examples/rules.json --strict

# 3. Run built-in bus protocol suite (handshake | apb | axil)
python -m wave_assert protocol examples/buggy_handshake.vcd --proto handshake --reset "rst_n == 0" --strict

# 4. Export Markdown or JSON assertion report with counterexample traces
python -m wave_assert check examples/buggy_handshake.vcd --rules examples/rules.json --format md
```

## Features

- **IEEE 1364 VCD Sampler (Preponed Region Semantics)**
  - Parses `$timescale`, hierarchical `$scope` / `$var`, scalar (`0/1/x/z`) and vector (`b...`) value changes, and samples pre-edge signal vectors on every `posedge` (or `negedge`) with optional reset gating (`--reset "rst_n == 0"`).
- **SVA-Style Temporal Assertion Engine (`check`)**
  - `always` / `never`: cycle-by-cycle X/Z-aware boolean & arithmetic invariants
  - `no_x`: flags `X`/`Z` contamination on control/data signals after reset
  - `implies_next`: bounded latency `trigger |-> ##[min:max] response`
  - `stable_until`: verifies signals stay unchanged from `hold` until `release`
  - Tracks `triggers`, `passes`, `fails`, and `vacuous` coverage (`--fail-on-vacuous`).
- **Built-in Bus Protocol Suites (`protocol --proto handshake|apb|axil`)**
  - `handshake`: checks `valid` + payload stability while stalled (`!ready`) and `X/Z` control sanity.
  - `apb`: checks `PSEL` / `PENABLE` 2-phase (`SETUP -> ACCESS`) transitions and `PADDR`/`PWDATA` stability until `PREADY`.
  - `axil`: checks `AW`/`W`/`AR` channel stability and rejects spurious `BVALID` / `RVALID` responses without prior handshakes.
- **ASCII Counterexample Waveforms**
  - Every failed assertion renders a cycle-indexed signal window (`SIGNAL`, `time`, hex/scalar values) pinpointing the exact failing cycle.

## Development

Requires Python 3.10 or later; the implementation uses only the Python standard library.

```sh
python -m unittest discover -s tests -v
python -m compileall -q wave_assert tests
```

## License

Copyright © 2026 Ian684. Licensed under the MIT License; see [LICENSE](LICENSE).
