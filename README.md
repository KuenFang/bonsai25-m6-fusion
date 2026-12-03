# Bonsai 2.5 M6 Fusion

> **在特定場景下，將本地 2-bit 27B（7.36 GB）拉升至 DeepSeek-V4.1-Flash Max / GLM-5.3-Flash 水準的測試時擴展（Test-Time Scaling）架構與統一閘道器**
>
> *Pushing a local 7.36 GB 2-bit 27B model (`Ternary Bonsai 2.5 27B PQ2_0`) on a single RTX 5070 Ti 16 GB to DeepSeek-V4.1-Flash Max / GLM-5.3-Flash performance in targeted reasoning, coding, and PowerShell 5.1 engineering scenarios.*

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](#quick-start)
[![OpenAI Compatible](https://img.shields.io/badge/API-OpenAI%20Compatible-orange.svg)](#gateway-models)

---

## 核心定位（先說實話，不吹水）

這不是一個「吹噓 27B 2-bit 全方位秒殺 552B 雲端旗艦」的專案，而是一套**可公開拉取、可重現、經防過擬合盲測驗證**的測試時推論工程框架：

- **在特定場景下追平甚至反超雲端 Flash Max**：在單題競賽數學（`AIME 2026`）、單檔演算法編程（`LiveCodeBench v6`）、與經領域規範＋語法樹接地強化後的真實單模組工程任務（`Real-Past-50`，含 Windows PowerShell 5.1 實機執行驗證）中，本專案的 **M6 Fusion** 架構能將本地 7.36 GB 的 **Bonsai 2.5 27B** 拉升至 **`DeepSeek-V4.1-Flash Max`（AA `v5.0.2 = 32`）** 與 **`GLM-5.3-Flash Max`（AA `v5.0.2 = 28`）** 同級水準，且平均耗時僅 **`1.17x – 1.35x`**。
- **誠實物理邊界**：
  - 全方位綜合實力（對應 AA `v5.0.2`）約落在 **`23 – 25` 分檔**（大幅領先同體量原生 `Qwen3.8-27B xhigh = 20`，實質媲美 70B–120B 中型模型）。
  - 2-bit 27B 權重無法憑空變出未記憶的冷門長尾百科事實（`SimpleQA` 靠拒答止血而非高答對率），跨 10+ 檔案長程多輪 Agent 重構仍遜於雲端超大參數模型。

---

## 實測對照總表

硬體環境：單張消費級 **RTX 5070 Ti 16 GB**（`Q8 rk8v4` KV 池 `182,784 tokens`，4 路並發，`32K` Thinking Budget）。

| 測試基準 / 場景 | B2.5 裸跑 / 直連 | B2.5 `M5.2` / `M6 Fusion` 最強配置 | 雲端對照組 | 備註 |
|---|---:|---:|---|---|
| **`AIME 2026`**（全新 30 題） | `90.0%` | **`93.3%`** (`28/30`, **`1.28x`**) | `GLM-5.3-Flash` 官方 `85.0%` | **+8.3%**，防訓練汙染新題 |
| **`LiveCodeBench v6`**（30 題分層＋隱藏私測） | `86.7%` | **`90.0%`** (`27/30`, **`1.35x`**, `0` 回退) | `GLM-Flash 80.5%` / `DS V4.1-Flash Max ~89.7%` | **追平 V4.1-Flash Max**，僅公開範例修復、零私測洩漏 |
| **`AIME 24+25`**（全 60 / 配對 36 題） | `90.0%` (`60`) | **`90.0%`** (`60`) / **`94.4%`** (`36`) | `GLM-5.3-Flash M5.2 = 94.4%` (`36` 配對) | 同題配對打平 |
| **`AA-Omniscience 300`**（抗幻覺） | `-34.67`（幻覺 `48.0%`） | **`-7.00`**（幻覺 `17.7%`） | `GLM-5.3-Flash R1 = -15.00` | 幻覺率砍掉超過六成 |
| **`OOD-100` 四類盲測**（防過擬合） | 原版 `M5` 改錯 `10/100` | **`M5.2` 四戰全勝、`0/100` 零回退** | `SuperGPQA 56% / MBPP+ 88% / IFEval 80% / SimpleQA -12` | 驗證非對單一榜單過擬合 |
| **`Real-Past-50` 真實硬核任務**（補 PS5.1 後） | `82.0%` (`41/50`) | **`92.0%`** (`46/50`, `M6 NoLoRA`, `0` 逾時) | **`DeepSeek-V4.1-Flash Max = 92.0%`**（扣 1 逾時 `91.0%`） | **與 V4.1-Flash Max 同分**，均速更快（`59.4s` vs `84.3s` 於 PS5.1 復測） |

### 關鍵工程發現
1. **LoRA 精度稅（Precision Tax）**：在硬核程式／PowerShell 5.1／細微 API 陷阱題（`Real-Past-50`）上，開無審查 LoRA（`scale=1.0`）會造成約 **`-8%`** 精度損耗（`80%` vs `88%`）。因此本閘道器提供獨立 model ID `bonsai2.5-27b-nolora`，並強制 **Step 2 盲核永遠鎖定 `scale=0` 原版腦**。
2. **非對稱最強終審（`high → medium → max 32K`）**：解決多輪反思常見的「弱終審把對的答案改錯」問題，將 `OOD-100` 回退率從 `10/100` 壓至 **`0/100`**。
3. **PowerShell 5.1 專項強化＋真實 AST 接地**：透過 `docs/PS51_PLAYBOOK.md` 加上閘道器內建 `powershell.exe` `Parser::ParseInput` 靜態語法樹檢查，將 `PS5.1` 實機執行通過率從 `6/10 → 9/10`（直連）與 `7/10 → 9/10`（M6 NoLoRA）。

---

## M6 Fusion 六合一推論架構

```text
User Request (OpenAI /v1/chat/completions)
        │
        ▼
[ M6 Fusion Gateway (:8079) ]
  ├── 若含 tool_calls / 簡短閒聊 / direct model ──► 無損直連後端 (:8080)
  └── 複雜推理 / 程式 / PowerShell 5.1 任務：
        1. 雙路異溫並行 (T=0.15 嚴謹 + T=0.55 探索) ── 吃滿單卡 4 路 KV 併發
        2. PS5.1 自動注入 Playbook + 真實 Parser::ParseInput AST 掃雷
        3. 高信心共識早停 (雙路一致 & 語法通過 & 非冷門事實風險 → 秒交卷)
        4. 分歧或冷門事實 → 剝離 CoT + 空上下文獨立盲核 (CoVe v2, scale=0)
        5. 非對稱最強終審 (max 32K) 裁決並防回退
```

---

## Quick Start（公開拉取與快速上手）

### 1. 拉取專案
```bash
git clone https://github.com/KuenFang/bonsai25-m6-fusion.git
cd bonsai25-m6-fusion
```

### 2. 環境需求
- Python `3.10+`（僅依賴標準函式庫，無需額外 pip 套件即可啟動 `gateway/m6_fusion_gateway.py`）
- 任一相容 OpenAI `/v1/chat/completions` 的本地推理後端（預設連向 `http://127.0.0.1:8080`，例如 `ninfer-serve` / `llama-server` 跑 `Bonsai 2.5 27B`）
- （選配）Windows 環境下 `powershell.exe` 5.1 用於啟用 PowerShell AST 接地檢查

### 3. 啟動 M6 Fusion Gateway（`8079`）
```bash
python gateway/m6_fusion_gateway.py --host 127.0.0.1 --port 8079 --upstream http://127.0.0.1:8080
```

### 4. 執行端對端驗收測試（7 項 E2E）
```bash
python gateway/test_m6_gateway_e2e.py
```

### <a id="gateway-models"></a>5. 可用 Model ID 與動態 LoRA 切換
| Model ID | 模式 | LoRA 狀態 | 建議用途 |
|---|---|---|---|
| `bonsai2.5-27b-nolora` | M6 Fusion | 關閉 (`scale=0`) | **硬核程式、PowerShell 5.1、數學、系統工程首選** |
| `bonsai2.5-27b` | M6 Fusion | 開啟 (`scale=1.0`) | 預設綜合模式（Step 2 盲核仍自動 `scale=0`） |
| `bonsai2.5-27b-direct-nolora` | 單輪直連 | 關閉 (`scale=0`) | 低延遲簡單技術問答 |
| `bonsai2.5-27b-direct` | 單輪直連 | 開啟 (`scale=1.0`) | 低延遲創作／對話 |

亦支援單次請求動態覆寫：
- Request Body：`"lora": []`（關閉）或 `"lora": [{"id": 0, "scale": 1.15}]`
- HTTP Header：`X-Bonsai-Lora: off` / `on` / `1.15`

---

## 目錄結構

- `gateway/` — `m6_fusion_gateway.py`（核心閘道器）與 `test_m6_gateway_e2e.py`（7 項 E2E 測試）
- `docs/` — `PS51_PLAYBOOK.md`、`PS51_AGENTS_SNIPPET.md`、完整多階段實測報告
- `configs_sanitized/` — 去敏版 `start-bonsai.ps1`、`codex-model-catalog.json`、客戶端喚醒外掛與設定範本
- `benchmarks_scripts/` — 全套評測與消融對照腳本（`M5.2`、`M6`、`OOD-100`、`Single-Max`、`Personal-100`、`Real-Past-50`、`PS5.1`）
- `datasets_sanitized/` — 去敏版 `personal_100.jsonl` 與 `real_past_50.jsonl`
- `results_summaries/` — 各基準完整進度與統計摘要 JSON

---

## 歡迎回饋、實測與貢獻（Feedback & Contributions）

本專案完全公開，歡迎拉取使用並透過 **GitHub Issues / Pull Requests** 提供回饋：
- **回報你的實測數據**：如果你在其他 27B / 32B / 70B 本地模型或不同題庫跑了 M6 Fusion，非常歡迎開 Issue 分享結果與延遲倍率！
- **貢獻新領域 Playbook ＋ 靜態檢查器**：目前內建 Windows PowerShell 5.1 的 Playbook 與 AST 接地檢查；非常歡迎提交 Bash / Python / Rust / SQL / TypeScript 等領域擴充。
- **挑戰與抓蟲**：發現早停門檻盲點、邊界條件 Bug、或更省算力的驗證策略，請直接提 Issue 或 PR！

詳見 [CONTRIBUTING.md](CONTRIBUTING.md)。

---

## License

本專案採用 [MIT License](LICENSE) 開源釋出。
