# `wave-assert` 開發規劃書

> **定位**：零外部依賴的 VCD 波形時序斷言（SVA-style Temporal Assertions）與匯流排協定（Valid-Ready / APB3 / AXI4-Lite）離線驗證引擎，附帶反例 ASCII 波形視窗（Python 3.10+）。

## 1. 為什麼這個工具更強且實用？

開源模擬器（`iverilog`、基礎 Verilator）原生不支援完整 SystemVerilog Assertions（SVA）或商用 VIP（Verification IP）協定檢查，而工程師在看模擬波形時往往只靠肉眼檢查「`valid` 沒拉住就掉下去」、「`req` 發出超過 4 個 cycle 沒回 `ack`」、「APB `SETUP -> ACCESS` 違反協定」。

`wave-assert` 直接讀取任意模擬器輸出的標準 **IEEE 1364 VCD** 波形檔，在 Python 裡完成：
- **離線 SVA 時序斷言引擎**：支援 `always`、`never`、`no_x`、`implies_next`（`trigger |-> ##[min:max] response`）與 `stable_until`
- **內建三大匯流排協定檢查器（VIP-lite）**：
  1. **Valid-Ready Handshake（AXI-Stream 等）**：檢查等待 `ready` 期間 `valid` 與 `payload` 不得變更或撤銷
  2. **AMBA APB3/4**：檢查 `PSEL -> PENABLE` 兩階段狀態機與等待 `PREADY` 期間位址/寫入資料穩定性
  3. **AXI4-Lite**：檢查 `AWVALID` / `WVALID` / `ARVALID` 穩定性、未握手的異常 `BVALID` / `RVALID` 回應與 `X/Z` 檢查
- **反例 ASCII 波形圖 + 覆蓋率統計**：每條失敗斷言自動擷取失敗前後數個 cycle 的 ASCII 時序波形與觸發/通過/空過（Vacuous）次數

---

## 2. 專案結構（相容 Python 3.10+）

```text
wave-assert/
├── PLAN.md
├── pyproject.toml
├── README.md
├── LICENSE
├── .gitignore
├── .github/workflows/ci.yml
├── docs/images/               # banner.png, social-preview.png, demo.gif
├── examples/
│   ├── clean_handshake.vcd    # 合法 Valid-Ready + APB3 交易波形
│   ├── buggy_handshake.vcd    # 含 valid 早掉、payload 突變與 ACK 超時的波形
│   └── rules.json             # 宣告式時序斷言規格
├── wave_assert/
│   ├── __init__.py
│   ├── __main__.py
│   ├── vcd.py                 # IEEE 1364 VCD 解析器、時鐘取樣器與 ASCII 波形繪製
│   ├── expr.py                # 支援 X/Z 感知的安全條件運算式求值器
│   ├── protocols.py           # Valid-Ready / APB3 / AXI4-Lite 協定狀態機檢查器
│   ├── engine.py              # SVA 風格時序斷言引擎（含反例視窗與覆蓋率）
│   ├── render.py              # text / json / md 報告格式化
│   └── cli.py                 # argparse CLI (`check`, `protocol`, `inspect`)
└── tests/
    └── test_wave_assert.py
```
