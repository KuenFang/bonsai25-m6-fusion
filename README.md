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
- Python `3.10+`，並安裝閘道器相依套件：
  ```bash
  pip install -r requirements.txt
  ```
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

## 採用與參考來源（References & Credits）

本專案的 **M6 Fusion** 測試時擴展架構、閘道器工程設計與評測基準，吸收並致敬以下公開論文、開源專案與權威題庫：

### 1. 測試時擴展架構與論文靈感（M6 Fusion 六合一來源）
| 來源專案 / 論文 | 核心採用思想 | 連結 |
|---|---|---|
| **CoVe (Chain-of-Verification)** *(Dhuliawala et al., Meta AI / ETH Zurich)* | 強制剝離一輪思考鏈（CoT）＋空上下文獨立驗證計畫與盲核執行（Factored Verification），大幅降低幻覺與確認偏誤 | [arXiv:2309.11495](https://arxiv.org/abs/2309.11495) |
| **Archon** *(Saad-Falcon et al., Stanford / UW)* | 多採樣並行與融合（Multi-Sampling + Ensembling/Fusion）思想，用於吃滿單卡 4 路 KV 併發跑雙路異溫並行 | [arXiv:2409.15254](https://arxiv.org/abs/2409.15254) · [ScalingIntelligence/Archon](https://github.com/ScalingIntelligence/Archon) |
| **DeepConf (Deep Think with Confidence)** *(Fu et al., Meta AI / UCSD)* | 推論期信心過濾與高共識早停機制，避免對已收斂題浪費額外思考算力 | [arXiv:2508.15260](https://arxiv.org/abs/2508.15260) · [facebookresearch/deepconf](https://github.com/facebookresearch/deepconf) |
| **ThinkBooster** *(Unified Test-Time Scaling Framework)* | 統一測試時擴展策略調度與準確率—延遲帕累托權衡，壓低平均牆鐘時間至 `1.28x–1.35x` | [arXiv:2606.06915](https://arxiv.org/abs/2606.06915) · [IINemo/thinkbooster](https://github.com/IINemo/thinkbooster) |
| **S\* / SkyThought** *(Li et al., UC Berkeley / NovaSky-AI)* | 並行＋序列迭代修正與執行回饋接地（Execution-Grounded Selection），應用於 LiveCodeBench 公開範例反例修復與 PowerShell 5.1 AST 語法樹檢查 | [arXiv:2502.14382](https://arxiv.org/abs/2502.14382) · [NovaSky-AI/SkyThought](https://github.com/NovaSky-AI/SkyThought) |
| **OptiLLM** *(codelion)* | OpenAI API 相容最佳化代理閘道架構（以 model ID 切換推論策略，無縫相容既有客戶端與 Agent 管線） | [codelion/optillm](https://github.com/codelion/optillm) |

### 2. 底座模型、推理生態與相依套件
- **Ternary Bonsai 2.5 27B**（PrismML）：[prism-ml/Ternary-Bonsai-2.5-27B-GGUF](https://huggingface.co/prism-ml/Ternary-Bonsai-2.5-27B-GGUF) · [PrismML-Eng/Bonsai-demo](https://github.com/PrismML-Eng/Bonsai-demo) · [PrismML-Eng/llama.cpp](https://github.com/PrismML-Eng/llama.cpp)
- **Python 閘道器與非同步 I/O**：[FastAPI](https://github.com/fastapi/fastapi)、[Uvicorn](https://github.com/encode/uvicorn)、[aiohttp](https://github.com/aio-libs/aiohttp)
- **PowerShell 5.1 AST 語法樹解析**：Windows 內建 `.NET` `System.Management.Automation.Language.Parser::ParseInput`（[Microsoft Learn PowerShell 文件](https://learn.microsoft.com/powershell/scripting/overview)）

### 3. 公開評測基準與對照錨點
- **Artificial Analysis Leaderboard (`v5.0.2`) & AA-Omniscience**：[artificialanalysis.ai/leaderboards/models](https://artificialanalysis.ai/leaderboards/models)
- **AIME 2024 / 2025 / 2026**：MAA（American Invitational Mathematics Examination）公開數學競賽試題
- **LiveCodeBench (`v6`)**：[livecodebench.github.io](https://livecodebench.github.io/) · [LiveCodeBench/livecodebench.github.io](https://github.com/LiveCodeBench/livecodebench.github.io)
- **GPQA Diamond**：Rein et al. — [arXiv:2311.12022](https://arxiv.org/abs/2311.12022) · [idavidrein/gpqa](https://github.com/idavidrein/gpqa)
- **HumanEval+ & MBPP+**：EvalPlus — [evalplus/evalplus](https://github.com/evalplus/evalplus)
- **MMLU-Pro**：TIGER-AI-Lab — [TIGER-AI-Lab/MMLU-Pro](https://github.com/TIGER-AI-Lab/MMLU-Pro)
- **SuperGPQA**：M-A-P — [arXiv:2502.14739](https://arxiv.org/abs/2502.14739) · [SuperGPQA/SuperGPQA](https://github.com/SuperGPQA/SuperGPQA)
- **IFEval**：Google Research — [arXiv:2311.07911](https://arxiv.org/abs/2311.07911) · [google-research/instruction_following_eval](https://github.com/google-research/google-research/tree/master/instruction_following_eval)
- **SimpleQA**：OpenAI — [arXiv:2411.04368](https://arxiv.org/abs/2411.04368) · [openai/simple-evals](https://github.com/openai/simple-evals)

### 4. 雲端對照模型
- **DeepSeek-V4.1-Flash Max**（DeepSeek）與 **GLM-5.3-Flash Max**（Zhipu AI / Z.ai）僅作為公開數據與同題對照基準引用；本專案不包含任何第三方模型權重或 API 金鑰。

---

## License

本專案採用 [MIT License](LICENSE) 開源釋出。
