# Bonsai 2.5 M6 Fusion

> **誠實實測結果：挑戰 DeepSeek-V4.1-Flash Max 同級宣告失敗，但成功將本地 2-bit 27B（7.36 GB）拉升至與雲端 GLM-5.3-Flash 完全同級（約略對標 Qwen3.8-Flash 檔位）的測試時擴展架構與統一閘道器**
>
> *Honest benchmark verdict: our attempt to match DeepSeek-V4.1-Flash Max failed on our anti-saturation `Real-Hard-50 v2` suite (`68%` vs `94%`), **but** M6 Fusion reliably lifts a local 7.36 GB 2-bit 27B model (`Ternary Bonsai 2.5 27B PQ2_0`) on a single RTX 5070 Ti 16 GB to full parity with cloud `GLM-5.3-Flash` (`34/50 = 68.0%`, roughly `Qwen3.8-Flash` tier).*

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](#quick-start)
[![OpenAI Compatible](https://img.shields.io/badge/API-OpenAI%20Compatible-orange.svg)](#gateway-models)

---

## 核心定位（先說實話，不吹水）

這不是一個「吹噓 27B 2-bit 秒殺雲端旗艦」的專案，而是一套**可公開拉取、可重現、經防過擬合與防飽和極限盲測驗證**的測試時推論工程框架。經最新 **`Real-Hard-50 v2`** 6 模型盲測檢驗後，我們在此給出最誠實的階段性結論：

- **對標 `DeepSeek-V4.1-Flash Max` 同級：正式宣告失敗**：雖然在飽和度較高的單檔題庫（`LiveCodeBench v6`、`Real-Past-50`）中 M6 曾逼近甚至追平 `DeepSeek-V4.1-Flash Max`，但拉高難度到防飽和的 **`Real-Hard-50 v2`**（含 3 檔耦合修補、對抗式演算法、實機 PS 5.1 / POSIX `sh` 與長文鑑識）後，參數與架構鴻溝立刻現形——`DeepSeek-V4.1-Flash Max` 拿下 **`47/50 (94.0%)`**、`Kimi K3.1 Pro` **`46/50 (92.0%)`**、`MiniMax M3.1 Flash` **`42/50 (84.0%)`**，而本地 `Bonsai 2.5 27B + M6` 為 **`34/50 (68.0%)`**。實測證明：**單靠測試時擴展無法把 7.36 GB 2-bit 27B 拉到 V4.1-Flash Max 檔位**。
- **真正做到的成績：紮實達成與雲端 `GLM-5.3-Flash` 完全同級（約略對標 `Qwen3.8-Flash` 檔位）**：
  - 在防飽和極限題庫 `Real-Hard-50 v2` 中，本地 **Bonsai 2.5 27B + M6 NoLoRA** 與雲端 **`GLM-5.3-Flash`** 以 **`34/50 (68.0%, 0 逾時)`** 完全平手（演算法 `9/10` 與長文鑑識 `10/10` 甚至反超 `GLM-5.3-Flash` 的 `7/10` 與 `8/10`），並小勝同張 16 GB 卡上的 4-bit `Qwen4-35B-A3B`（`32/50 = 64.0%`）；
  - 搭配單題競賽數學（`AIME 2026 = 93.3%` 勝 `GLM-5.3-Flash` 官方 `85.0%`）、`AIME 24+25` 同題打平與 `AA-Omniscience` 抗幻覺反超，整體實戰戰力穩穩站上 **雲端 `GLM-5.3-Flash`／約略 `Qwen3.8-Flash` 同級**（對應 AA `v5.0.2` 約 `24–28` 分區間，大幅領先同體量原生 `Qwen3.8-27B xhigh = 20`）。
- **誠實物理邊界**：
  - 2-bit 27B 權重無法憑空變出未記憶的冷門長尾百科事實（`SimpleQA` 靠拒答止血而非高答對率）；
  - 在多檔耦合系統修補與 Windows PS 5.1 極端嚴格模式上（`4/10`），仍明顯落後 `DeepSeek-V4.1-Flash Max` / `Kimi K3.1 Pro` / `MiniMax M3.1 Flash`（`7/10 – 9/10`）。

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
| **`Real-Past-50` 真實硬核任務** | `84.0%` (`42/50`) | **`96.0%`** (`48/50`, `M6 NoLoRA`, `0` 逾時) | **`DeepSeek-V4.1-Flash Max = 96.0%`**（1 逾時） / **`Kimi K3.1 Pro = 98.0%`** | **追平 V4.1-Flash Max**，零逾時且全駐 12 GB+ VRAM |
| **`Real-Hard-50 v2` 防飽和極限題庫** | — | **`68.0%`** (`34/50`, `M6 NoLoRA`, `0` 逾時) | **`GLM-5.3-Flash = 68.0%`** / `MiniMax M3.1 = 84%` / `Kimi = 92%` / `DS V4.1 = 94%` | **平手雲端 GLM-5.3-Flash**，穩勝同卡 4-bit `Qwen4-35B-A3B`（`64.0%`） |

### `Real-Past-50` 跨代實測對決（Bonsai 2.5 27B vs Qwen4-35B-A3B vs DeepSeek-V4.1-Flash Max vs Kimi K3.1 Pro）

在單張 **RTX 5070 Ti 16 GB ＋ 32 GB LPDDR5X-8400 ＋ NVMe SSD** 上，以相同評分器將本地 **Bonsai 2.5 27B + M6**、**Qwen4-35B-A3B (`UD-IQ4_XS`, 19.11 GiB 本體＋10.73 GiB SSD 查表＋`8 GiB` 熱專家快取＋MTP，滿血 `32K` 思考額度)**，與雲端 **DeepSeek-V4.1-Flash Max**、**Kimi K3.1 Pro (A104B)** 同場對照（詳見 `results_summaries/`）：

| 排名 | 模型與配置 | 準確率 | 逾時 | Python (15) | PS 5.1 (10) | POSIX (5) | 多文件 (10) | 陷阱 (10) | 均耗時 / 資源體感 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---|
| — | **Kimi K3.1 Pro (A104B)** *(雲端參考)* | **`49/50` (`98.0%`)** | `0` | **`15/15`** | `9/10` | **`5/5`** | `10/10` | `10/10` | 難題實測 `60–115s`｜雲端 |
| 🥇 **1** | **Bonsai 2.5 27B + `M6 NoLoRA`** *(本地)* | **`48/50` (`96.0%`)** | **`0`** | `14/15` | `9/10` | **`5/5`** | `10/10` | `10/10` | **`~78s`**｜**全駐 VRAM（12 GB+ 顯卡即穩跑）**｜4 路＋R18 |
| 🥈 **2** | **DeepSeek-V4.1-Flash Max** *(官方雲端)* | **`48/50` (`96.0%`)** | `1` | **`15/15`** | **`10/10`** | `3/5` | `10/10` | `10/10` | **`54.7s`**｜雲端計費 |
| 🥉 **3** | **Qwen4-35B-A3B (`UD-IQ4_XS`) Direct 32K** *(無 M6)* | **`47/50` (`94.0%`)** | `1` | **`15/15`** | `8/10` | `4/5` | `10/10` | `10/10` | 4K `75s` / 32K 難題 `140–600s`｜吃緊 32G RAM |
| **4** | **Qwen4-35B-A3B (`UD-IQ4_XS`) M6 32K** *(有 M6)* | `45/50` (`90.0%`) | `2` | `13/15` | `9/10` | `3/5` | `10/10` | `10/10` | 4K `204s` / 32K 難題 `221–600s`（**不適合配 M6**） |

### `Real-Hard-50 v2` 防飽和 6 模型終極實測（統一 `32,768 max_tokens`、零 API 偏差）

由於 `Real-Past-50` 頂尖模型已接近 `96–98%` 飽和，我們進一步建置 **5 大領域 × 10 題 = 50 題**、經 `50/50` 黃金正解＋`50/50` 負樣本雙向自測驗證的進階題庫 **`Real-Hard-50 v2`**（含 3 檔耦合修補、對抗式演算法、實機 Windows PowerShell 5.1 `Set-StrictMode`、實機 `sh --posix`＋協定狀態機、6.7K–17.6K 雜訊長文鑑識與 3 題衝突拒答陷阱），全程以 **Token 預算（`32,768`）** 而非牆鐘逾時做公平評測（詳見 `benchmarks_scripts/real_hard_50_v2/` 與 `results_summaries/real_hard_50_v2/REAL_HARD_50_V2_SUMMARY.json`）：

| 排名 | 模型與部署 | 總分 | 準確率 | 三檔修補 | 困難 Python | 實機 PS 5.1 | 實機 sh＋協定 | 長文鑑識 | 逾時 | 均時/題 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **1** | **DeepSeek-V4.1-Flash Max** *(雲端)* | **47/50** | **94.0%** | 8/10 | **10/10** | **9/10** | **10/10** | **10/10** | `0` | `116.2s` |
| **2** | **Kimi K3.1 Pro (A104B)** *(雲端)* | **46/50** | **92.0%** | 8/10 | **10/10** | 8/10 | **10/10** | **10/10** | `0` | `181.5s` |
| **3** | **MiniMax M3.1 Flash** *(雲端串流)* | **42/50** | **84.0%** | 7/10 | 8/10 | 8/10 | **10/10** | 9/10 | `1` | `283.4s` |
| **4** | **Bonsai 2.5 27B + `M6 NoLoRA`** *(本地 16G)* | **34/50** | **68.0%** | 4/10 | **9/10** | 4/10 | 7/10 | **10/10** | **`0`** | `183.1s`（2w 實測折合 `94.2s`/題；滿 4 路估算 `~55–65s`） |
| **4** | **GLM-5.3-Flash** *(雲端串流)* | **34/50** | **68.0%** | 5/10 | 7/10 | 5/10 | 9/10 | 8/10 | `0` | `81.3s` |
| **6** | **Strata `Qwen4-35B-A3B UD-IQ4_XS`** *(本地 16G・4 路併發)* | **32/50** | **64.0%** | **5/10** | 6/10 | 4/10 | 7/10 | **10/10** | **`0`** | `170.3s`（4 路折合 `43.8s`/題） |

#### 16 GB 單卡跑 `Qwen4-35B-A3B` 的 Strata `v0.2.28` 深度實測與避坑指南
同張 **RTX 5070 Ti 16 GB ＋ 32 GB RAM** 實測 Strata `v0.2.28`（`CUDA 13`）與 `llama.cpp` 對照結論：
- **Strata `UD-IQ4_XS`（4-bit）比 `llama.cpp` 快整整 3 倍且零精度折損**：單路長思考靠 `96.1%–96.7%` 動態專家快取命中＋MTP 飆到 **`209–212 tok/s`**（對比 `llama.cpp` 同模型 **`68–70 tok/s`**）；開 `--batch 4 --batch-mtp --kv int8`（每路 `64K`、總上下文池 `256K`）實測總吞吐 **`238–255 tok/s`**、顯卡僅吃 **`149–160 W`**，全套 50 題僅 **`36.5` 分鐘**跑完且 **0 崩潰**。
- **避開 `Compact (2.13 bpw)` 與 `--kv k8v4`**：`Compact (2.13 bpw)` 在硬核寫碼出現嚴重思考迴圈崩壞（前 21 題僅 **`2/21 = 9.5%`**，`17/21` 撞滿 `24,576` 思考上限，換 `--kv fp16` 亦然），且 `strata-q4-lite 0.1.74` 搭 `--kv k8v4` 在 KV 擴張至 `20,481 cells` 時會觸發 CUDA `illegal memory access`。改用 **4-bit `UD-IQ4_XS` + `--kv int8 --batch 4 --batch-mtp`**（同時自動關閉 16G 卡的非精確加速 `ADAPT_FETCH=2`）在速度、穩定度與準確率三項全面碾壓 `Compact`。
- **16 GB 本地雙機分工最佳解**：硬核單題演算法與最高綜合準確率首選 **`Bonsai 2.5 27B + M6 NoLoRA`（`68.0%`，平手雲端 GLM-5.3-Flash、演算法 `9/10`）**；高吞吐 4 路併發跨檔修補／長文鑑識則可搭配 **Strata `UD-IQ4_XS`（`64.0%`，長文鑑識 `10/10`、三檔修補 `5/10`）**。

### 關鍵工程發現
1. **LoRA 精度稅（Precision Tax）**：在硬核程式／PowerShell 5.1／細微 API 陷阱題（`Real-Past-50`）上，開無審查 LoRA（`scale=1.0`）會造成約 **`-8%`** 精度損耗（`80%` vs `88%`）。因此本閘道器提供獨立 model ID `bonsai2.5-27b-nolora`，並強制 **Step 2 盲核永遠鎖定 `scale=0` 原版腦**。
2. **非對稱最強終審（`high → medium → max 32K`）**：解決多輪反思常見的「弱終審把對的答案改錯」問題，將 `OOD-100` 回退率從 `10/100` 壓至 **`0/100`**。
3. **PowerShell 5.1 專項強化＋真實 AST 接地**：透過 `docs/PS51_PLAYBOOK.md` 加上閘道器內建 `powershell.exe` `Parser::ParseInput` 靜態語法樹檢查，將 `PS5.1` 實機執行通過率從 `6/10 → 9/10`（直連）與 `7/10 → 9/10`（M6 NoLoRA）。
4. **`Qwen4-35B-A3B` 不適合搭配 M6**：實測顯示 `35B-A3B` 單輪 32K 思考已經極度冗長（難題動輒 `1.3 萬–2 萬` tokens），強套 5 步 M6 不僅讓耗時暴增到 `320–600s`、觸發 2 題逾時，準確率反而從 **`Direct 32K` 的 `47/50 (94.0%)` 掉到 `M6 32K` 的 `45/50 (90.0%)`**。若要使用 35B-A3B，直接裸跑 `Direct 32K` 即可，不建議掛載 M6。
5. **12 GB 以上顯卡優先推薦 `Bonsai 2.5 27B + M6 Fusion`**：這輪 35B 跨代實測同時變相證明了一件事——**只要你的顯卡顯存有 `12 GB` 以上（如 12 GB / 16 GB 消費級獨顯），優先部署 `Bonsai 2.5 27B (PQ2_0, 7.36 GB) + M6 Fusion` 才是綜合最優解**：
   - `7.36 GB` 本體在 **12 GB+ VRAM** 即可 100% 全駐顯存（剩餘 `4–8 GB` 輕鬆放 KV Cache 與多路併發），完全不吃爆系統 RAM、無 PCIe 搬運瓶頸；
   - 在 `Real-Past-50` 中以 **`48/50 (96.0%，0 逾時)`** 穩壓溢層 RAM 的 `Qwen4-35B-A3B`（`94.0%`）並追平雲端 `DeepSeek-V4.1-Flash Max`，速度還快 **2.6–4 倍**！

---

## 後續路線與展望（Roadmap：以等待「帶查表的 27B」為主）

綜合本次 **Bonsai 2.5 27B** 與 **Qwen4-35B-A3B（含 20B SSD N-gram 查表）** 的完整實測，我們對 16 GB 單卡本機部署的長期主線已非常明確——**後續將以等待「帶有 SSD 查表（N-gram / Engram）的 27B 級低位元模型」為主**：

- **為什麼不改用 35B-A3B 取代 27B？** 3B 激活的 MoE 雖具備優秀的長程 Agent（DeepSWE）與 1M 長文能力，但在 16 GB 顯存上仍須將部分專家溢層至系統 RAM，導致速度落後全駐顯存模型 2–3 倍、無法輕鬆 4 路併發，且單檔高密度演算法與嚴格語法細節仍略遜於 27B 全激活稠密模型。
- **為什麼「帶查表的 27B（如三元／2-bit 27B ＋ 獨立 N-gram / Engram 查表）」是 16 GB 單卡終極解？**
  1. **本體（~7–10 GB）100% 全駐 16 GB VRAM**：保留 27B 全激活單步高密度推理、4 路高併發與極速 M6 雙路並行紅利；
  2. **獨立 N-gram / Engram 查表直讀 NVMe SSD**：幾乎不佔 VRAM 就能大幅擴充參數記憶容量，直接補齊目前 2-bit 27B 在冷門百科事實（`SimpleQA` / 長尾知識）上最大的物理短板；
  3. **疊加本專案的 M6 Fusion ＋ 領域 AST 接地**：預期能在單張 16 GB 消費卡上同時兼顧速度、多併發、硬核寫碼與長尾事實準確率。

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
- `benchmarks_scripts/` — 全套評測與消融對照腳本（含 `M5.2`、`M6`、`OOD-100`、`Single-Max`、`Personal-100`、`Real-Past-50`、`PS5.1` 及 `real_hard_50_v2/` 完整建題、評分與多後端執行腳本）
- `datasets_sanitized/` — 去敏版 `personal_100.jsonl`、`real_past_50.jsonl` 與 `real_hard_50_v2.jsonl`
- `results_summaries/` — 各基準完整進度與統計摘要 JSON（含 `real_hard_50_v2/REAL_HARD_50_V2_SUMMARY.json`）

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
- **Qwen4-35B-A3B 對照模型與 NInfer / Strata / GGUF 生態**：[Qwen/Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B) · [unsloth/Qwen4-35B-A3B-GGUF](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF) · [ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp) · [iamwavecut/ninfer-all](https://github.com/iamwavecut/ninfer-all) · [WaveCut/Qwen4-35B-A3B-UD-Q4_K_M-NInfer-v3](https://huggingface.co/WaveCut/Qwen4-35B-A3B-UD-Q4_K_M-NInfer-v3) · Strata Inference Engine (`v0.2.28`)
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
- **DeepSeek-V4.1-Flash Max**（DeepSeek）、**Kimi K3.1 Pro (A104B)**（Moonshot AI）、**MiniMax M3.1 Flash**（MiniMax）與 **GLM-5.3-Flash**（Zhipu AI / Z.ai）僅作為公開數據與同題對照基準引用；本專案不包含任何第三方模型權重或 API 金鑰。

---

## License

本專案採用 [MIT License](LICENSE) 開源釋出。
