# H3 Panel 2027-01-02

**繁體中文** | [English](README.en.md)

**直接驅動 [tela](https://github.com/sfumato-ai/tela) 的 MiniMax-H3 桌面控制台（Python + Tkinter）**

不開 ComfyUI、不開網頁。一個視窗完成 生圖 / 文生影片 / 首尾幀 / 多參考換人，模型常駐批次出片，並可用 [T8 提示詞節點](https://github.com/T8mars/comfyui-minimax-h3-prompt-enhancer-T8) 搭配本地 llama.cpp（支援 Qwen4-35B-A3B）一鍵優化提示詞。

> 作者：**Claude**（Anthropic 的 AI 助理），依使用者的需求逐步設計與撰寫。
> 本專案與 sfumato-ai、MiniMax、T8mars、Anthropic 皆無隸屬關係。

---

## 目錄

- [特色](#特色)
- [核心下載](#核心下載)
- [安裝](#安裝)
- [第一次設定](#第一次設定)
- [使用方式](#使用方式)
- [提示詞優化（T8 節點 + llama.cpp / Qwen4）](#提示詞優化t8-節點--llamacpp--qwen4)
- [執行引擎：serve 與 render](#執行引擎serve-與-render)
- [資料夾結構](#資料夾結構)
- [擴充](#擴充)
- [常見問題](#常見問題)
- [版本紀錄](#版本紀錄)
- [授權與致謝](#授權與致謝)

---

## 特色

| | |
|---|---|
| **直接呼叫 tela** | 不經過網頁後端；設定按「套用」寫入後讀回確認，下一個任務一定使用新設定 |
| **模型常駐批次** | 預設用 `tela serve`：主模型與 LoRA 只載入一次，之後每個任務直接生成；設定改變才自動重啟 |
| **四種生成模式** | 生圖（H3-Image，可多張參考圖）、文生影片（T2VA）、首尾幀（I2VA / L2VA / FL2VA）、多參考 / 換人（Ref2VA） |
| **MV 對嘴** | 整首歌用 tela 固定窗長一次生成，每一窗可各自設定鏡頭與動作，窗與窗由 tela 融合 |
| **短劇** | 讀台詞 CSV、聲音與人物圖，同一場景的台詞用分窗串成一支影片，再由 FFmpeg 依 CSV 加字幕、背景音樂並合併成整集 |
| **多個 LoRA** | 任意數量依序串接，強度不設限（可負值，適用滑桿類 LoRA），模式 auto / fold / branch / ref |
| **提示詞優化** | 一鍵把簡短描述＋參考圖交給 T8 節點，改寫成 H3 格式後放回；支援 OpenAI 相容 API（本機或線上） |
| **已存設定** | 每個分頁可把整組表單（提示詞、素材、模型、LoRA、尺寸）存成名稱，一鍵叫回 |
| **素材原地使用** | 指定素材資料夾，檔案不複製、不產生重複的 input；中文路徑自動處理 |
| **佇列與歷史** | 依序執行、即時日誌、取消、失敗原因（含 tela 最後輸出）、再跑一次、載回表單 |
| **拖曳與複製貼上** | tkinterdnd2 拖曳檔案；所有輸入框右鍵選單，Ctrl+C/V 在中文輸入法下也有效 |
| **多語系** | 繁體中文 / 簡體中文 / English，介面文字全部在 `locales/*.json` |
| **分頁即外掛** | 每個分頁是 `tabs/` 裡的一個 `.py`，主視窗自動載入；`plugins/` 可放你的其他腳本 |

---

## 核心下載

### 1. tela（必要）

H3 的 C++20 / CUDA 推理引擎。到 **[tela Releases](https://github.com/sfumato-ai/tela/releases/)** 下載 Windows 版，解壓後把 `tela.exe` 所在的 `bin` 資料夾放到本程式的 `tela\bin\`（或在設定中指定路徑）。

- 已在 **tela v0.6.3** 上使用（RTX 5090 / sm_120）。
- v0.5.18 起 `tela serve` 預設關閉舊的 `POST /render`，本程式會自動加上 `--allow-legacy-render`（見[常見問題](#常見問題)）。

### 2. H3 模型（必要）

放在 ComfyUI 的 `models` 資料夾（結構同 ComfyUI），本程式會自動偵測。核心組合：

| 類別 | 檔案 | 放在 | 來源 |
|---|---|---|---|
| 文字編碼器 | `qwen3vl_32b_minimax_h3_int8_convrot.safetensors`（約 27 GB） | `text_encoders/` | [Comfy-Org/MiniMax-H3](https://huggingface.co/Comfy-Org/MiniMax-H3) |
| 影片 VAE | `minimax_h3_video_vae_int8_convrot.safetensors` | `vae/` | Comfy-Org/MiniMax-H3 |
| 音訊 VAE | `minimax_h3_audio_vae_fp32.safetensors` | `vae/` | Comfy-Org/MiniMax-H3 |
| 圖片 VAE（生圖） | `ostris_h3_image_vae_fp16.safetensors` | `vae/` | [ostris/ostris_h3_image_vae](https://huggingface.co/ostris/ostris_h3_image_vae) |
| 主模型（擇需要的） | Ref2VA / FL2VA / H3-Image 的 INT8、INT4 或 NVFP4（50 系） | `diffusion_models/` | Comfy-Org/MiniMax-H3、[sfumato-ai/MiniMax-H3-NVFP4](https://huggingface.co/sfumato-ai/MiniMax-H3-NVFP4)、[sfumato-ai/MiniMax-H3-INT4](https://huggingface.co/sfumato-ai/MiniMax-H3-INT4) |
| 加速 LoRA（選用） | `pika_h3_flex_ref2va_v1_bf16`、`minimax_h3_fl2v_turbo_8step_…` 等 | `loras/` | Comfy-Org/MiniMax-H3 |

社群合併主模型（例如 Sulphur、10Eros 系列）也能用：`diffusion_models` 裡大於 5 GB、檔名不屬於其他模型家族（flux、wan、ltx…）的都會列出。

### 3. T8 提示詞節點（提示詞優化用）

**[comfyui-minimax-h3-prompt-enhancer-T8](https://github.com/T8mars/comfyui-minimax-h3-prompt-enhancer-T8)** — 安裝到 `ComfyUI/custom_nodes/`（`git clone` 即可）。需要 H3 Image 優化時請用 1.41 以上（已測試 1.45.0）。本程式直接載入節點程式碼，**不需要啟動 ComfyUI**。

### 4. llama.cpp（本地 LLM 用）

**[llama.cpp Releases](https://github.com/ggml-org/llama.cpp/releases)** — 下載 Windows CUDA 版，取得 `llama-server.exe`。

### 5. Qwen4-35B-A3B GGUF（建議的本地提示詞模型）

把 GGUF 主檔與對應的 `mmproj`（看參考圖需要）放到 `ComfyUI/models/LLM/`。建議設定見[下方](#qwen4-35b-a3b-建議設定)。

---

## 安裝

需求：Windows 10/11、NVIDIA GPU（tela 支援的架構）、網路（第一次安裝套件）。

1. 下載本專案（Code → Download ZIP 或 `git clone`），放到**路徑沒有中文**的位置，例如 `C:\Users\你\Desktop\h3panel`。
2. 雙擊 **`pythonSetup.bat`**（只需一次）：
   - 依序找本資料夾的 `python\`、`py -3`、`python`；都沒有時自動下載官方 **Python 3.12**，安裝到本資料夾 `python\`（不改系統 PATH、不影響 ComfyUI 的 Python）。
   - 找到的 Python 太舊或沒有 tkinter（例如嵌入版）時，也會自動改裝到 `python\`。
   - 安裝 `tkinterdnd2`、`numpy`、`pillow`、`requests`（官方 PyPI 失敗自動改用鏡像），最後逐一驗證。
   - 詢問是否安裝字幕燒錄外掛的 Whisper 套件（選用；有 NVIDIA 顯卡時再問是否安裝 GPU 用的 DLL，約 1.2 GB）。已安裝過的人重跑一次就能補裝。
3. 之後雙擊 **`H3Panel.bat`** 開啟。

> 批次檔刻意只用英文：cmd 會先用系統字碼頁（Big5）讀批次檔，檔案內的中文會造成指令被切壞。所有中文訊息都在 `python_env_setup.py` 裡。

---

## 第一次設定

開啟後到「**設定**」分頁：

| 欄位 | 說明 |
|---|---|
| tela.exe | 留空 = 自動找 `tela\bin\tela.exe`、`bin\tela.exe` 或 PATH |
| 模型資料夾 | 留空 = 自動偵測（環境變數 `TELA_MODELS` → `tela doctor` 回報的位置 → 常見 ComfyUI 位置） |
| 輸出資料夾 | 留空 = 本程式的 `outputs\`，依日期分資料夾 |
| 素材資料夾 | 選檔視窗預設開啟的位置；檔案原地使用 |
| 執行引擎 | `serve`（建議）或 `render` |
| 閒置自動卸載 | serve 閒置幾分鐘後卸載釋放顯存，0 = 不卸載 |

按「**套用**」→「**檢查環境**」：會顯示 tela 路徑、模型資料夾、找到的主模型與 LoRA 數量，以及 `tela doctor` 的結果。

---

## 使用方式

### 生成分頁

1. （選用）「已存設定」下拉選單載入常用組合。
2. 選主模型、採樣預設。
3. 加 LoRA：「＋ 加入 LoRA」可加多個，↑ 調整順序。
4. 放素材：拖曳到清單或按「加入」。參考圖依序對應 `<Picture 1>`、`<Picture 2>`…
5. 寫提示詞（可按「優化提示詞」由 T8 改寫）。
6. 按「**加入佇列 ▶**」。「查看 tela 指令」可先確認實際送出的內容。

| 分頁 | 素材 | 主要參數 |
|---|---|---|
| 生圖 | 參考圖（選用，最多 16） | 比例、2/4/8/16 MP、張數 |
| 文生影片 | — | 比例、短邊、秒數、聲音、分窗 |
| 首尾幀 | 首幀、尾幀（擇一即可，同一張 = 循環） | 比例（auto 跟隨首幀）、秒數 |
| 多參考 / 換人 | 參考圖、參考影片、參考音訊 | 聲音（forced = 原片聲音）、分窗 |
| MV | 角色圖、場景圖（可多張）、完整歌曲；選填純人聲、歌詞（LRC / SRT） | 窗長（124 / 141 / 294 / 362）、比例、短邊、二採放大；① 分窗 → 選幾窗試跑 → 加入佇列生成整首。歌手請用自己設計的虛擬角色 |
| 短劇 | 台詞 CSV、分鏡 CSV、分鏡圖（背景圖）資料夾、聲音資料夾、人物圖資料夾；選填背景音樂 | 生成方式（scene / line）、串接最長秒數、共用風格、句尾停頓、比例、短邊、整集字幕 |
| Viggle 換人 / 編輯 | 引導影片（畫布）、人物圖（swap 必填） | swap / edit、秒數（0 = 整段，最長 600 秒）、長片分窗、引導 / 輸出解析度、關鍵幀錨定 `--pins` |

幀數自動換算成 H3 需要的 `17k+5`（24 fps）。

**Viggle Remake**：需要 `viggle_remake_swap_pruned_int8_convrot` / `viggle_remake_edit_pruned_int8_convrot` 主模型（[Viggle/Viggle-Remake](https://huggingface.co/Viggle/Viggle-Remake)），切換 swap / edit 時主模型會自動跟著換。固定 `--remake on`、euler、CFG 1、各自的 6 步曲線；引導影片以 `:0.28mp` 縮小送入；秒數填 0 會用 ffprobe 讀整段長度。edit 模式可填關鍵幀號（`--pins`）錨定畫面。serve 引擎下這些以請求的 `options` 送出（`remake=on` 等），與 H3-tela Studio 的做法相同。

### 短劇範例

[![短劇範例](samples/drama/preview.jpg)](samples/drama)

[`samples/drama`](samples/drama) 是可直接跑的 10 句範例：台詞與分鏡 CSV、每句聲音、3 張人物圖，附步驟說明與[成品影片](samples/drama/result.mp4)（44 秒）。涵蓋章節、1～3 人旁白、對白、內心獨白、系統提示與換場景；寫自己的劇本時可照它的 CSV 格式。

1. 「短劇」分頁選 `lines.csv`、`shots.csv`、聲音資料夾 `wave`、人物圖資料夾 `roles`，分鏡／背景圖資料夾留空
2. 按「① 讀取專案」，再按「加入佇列」；跑完自動燒字幕並輸出成品

### 多個 LoRA

- 依序串接（tela 的 `--lora` 可重複），每次先送 `--lora none` 清掉 tela 自己的預設。
- 強度**不設限**，可輸入 ±10 或更多（負值為反向，適用年齡 / 胖瘦等滑桿 LoRA）。
- 模式 `auto`：一般主模型由 tela 決定（INT8 會 fold，不增加生成時間）；INT4 / NVFP4 主模型自動用 `branch`。
- 採樣預設帶的 LoRA 排最前；你加同一個檔案時以你的強度為準。
- 建議不要同時疊多個加速 LoRA（例如 pika ref2va + pika fl2va + turbo），容易互相干擾。

### 已存設定

每個分頁最上方：**儲存** 把目前整個表單存成名稱（提示詞、素材路徑、主模型、採樣預設、全部 LoRA、尺寸、秒數、種子）；**載入** 一鍵叫回，已被移走的素材會列出提醒；**刪除**。存在 `data/saved/<分頁>.json`。

此外每個分頁關閉時的內容會自動保留；「佇列與歷史」的「載回表單」可叫回任何一次生成的完整設定。

### MAGI2 分頁（選用）

用 tela 0.6.4 跑 MAGI-2 482B：文字或參考圖生成有聲影片，單次最長 8 秒。模型、顯存、記憶體、畫質都在這個分頁設定，與 H3 的設定無關；LLM 與佇列共用。

所有檔案放在同一個資料夾（子資料夾也會找），在分頁的「MAGI-2 資料夾」選它：

| 檔案 | 來源 |
|---|---|
| 主模型整個資料夾：[UD-EXL3-2.5](https://huggingface.co/sfumato-ai/MAGI-2-UD-EXL3-2.5)（170 GB）或 [Dynamic-NVFP4](https://huggingface.co/sfumato-ai/MAGI-2-Dynamic-NVFP4)（280 GB，僅 50 系） | sfumato-ai |
| `qwen3.5_27b_w4a8_int.safetensors`（18.3 GB） | [Alissonerdx/MAGI-2-ComfyUI](https://huggingface.co/Alissonerdx/MAGI-2-ComfyUI) |
| `tokenizer.json`，放進名稱含 `qwen35` 的子資料夾 | [Qwen/Qwen3.5-27B](https://huggingface.co/Qwen/Qwen3.5-27B) |
| `model.safetensors`，放進 `turbo-vaed` 子資料夾 | [sand-ai/MAGI-2-TurboVAED](https://huggingface.co/sand-ai/MAGI-2-TurboVAED) |
| `wan2.2_vae.safetensors`（用參考圖時需要） | [Comfy-Org/Wan_2.2_ComfyUI_Repackaged](https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/tree/main/split_files/vae) |
| `ear_vae_44k.pyt`（第一次使用時自動轉成 safetensors） | [earlab/EAR_VAE](https://huggingface.co/earlab/EAR_VAE/tree/main/pretrained_weight) |

- 提示詞可直接寫自然語言，參考圖依序稱為 `@Image1`、`@Image2`；「優化提示詞」依 tela 的 [MAGI-2 提示詞指南](https://github.com/sfumato-ai/tela/blob/main/docs/MAGI2_PROMPT_GUIDE.md)改寫
- MAGI-2 授權僅限非商業用途

### 成品的參數紀錄（`.meta.json`）

每支成功的影片 / 圖片旁邊會自動寫一個同名的 `.meta.json`，例如 `ref_170441_1566693740.mp4` → `ref_170441_1566693740.meta.json`：

| 欄位 | 內容 |
|---|---|
| `checkpoint` / `lora` / `lora2` / `size` / `seconds` / `frames` / `seed` / `prompt` | 與 Tela Studio 的 meta 格式相同（`tela_model_tag.py` 等工具可直接讀） |
| `loras` | 全部 LoRA：檔案、強度、模式 |
| `params` | 表單原樣（採樣預設、素材路徑、比例、秒數…） |
| `tela.serve_args` / `tela.render_request` | 實際送給 tela 的啟動參數與生成請求（render 引擎另有 `render_command`） |
| `tela_version` / `engine` / `elapsed_s` | tela 版本、執行引擎、總耗時 |
| `result` | tela 回傳的時間統計（wall_ms、dit_ms、decode_ms…，依 tela 版本而定） |

### 佇列與歷史

- 任務依序執行，顯示階段（載入模型 / 生成中）與已執行時間；serve 長時間沒有輸出時，每 15 秒顯示一次心跳。
- 「取消選取」「全部取消」「卸載 tela（釋放顯存）」。
- 歷史：開啟、在資料夾中顯示、再跑一次（新種子）、載回表單、錯誤訊息（含 tela 最後 20 行輸出）、刪除紀錄。

---

## 提示詞優化（T8 節點 + llama.cpp / Qwen4）

每個生成分頁的提示詞下方有「**優化提示詞**」：先寫簡短描述（例如「白衣劍客雨夜竹林拔劍」），放好參考圖，按下去後 T8 節點會改寫成 H3 原生格式（`subject_definitions` / `summary` / `detailed_description` …）並放回提示詞框。不滿意按「還原原文」或 Ctrl+Z。

| 分頁 | 呼叫的 T8 節點 | 一起送出 |
|---|---|---|
| 生圖 | MiniMax H3 Image（有參考圖 = 圖像編輯，沒有 = 文生圖） | 參考圖、比例 |
| 文生影片 | MiniMax H3（T2VA） | 秒數 |
| 首尾幀 | MiniMax H3（依放了哪幾張自動選 I2VA / L2VA / FL2VA） | 首幀、尾幀 |
| 多參考 / 換人 | MiniMax H3（Ref2VA） | 參考圖（最多 9 張） |

設定在「T8 提示詞 → ⚙ T8 設定」：

| 欄位 | 說明 |
|---|---|
| T8 節點資料夾 | 留空 = 由模型資料夾推算 `ComfyUI/custom_nodes/comfyui-minimax-h3-prompt-enhancer-T8` |
| API 網址 | 任何 OpenAI 相容網址（自動補 `/chat/completions`）：llama_on_demand、llama-server、LM Studio，或線上的 GPT / Gemini / Claude |
| API 模型名稱 / Key | 線上 API 必填；本機服務 Key 可留空 |
| 額外請求參數 | JSON，合併進每次請求 |
| 輸出語言 / 改寫幅度 | 中文 / English；strict / balanced / creative |

按「**測試 T8 節點**」確認有找到節點。

### Qwen4-35B-A3B 建議設定

**用內附的 llama_on_demand 外掛（建議）**：在 T8 設定按「使用 llama_on_demand 外掛」，自動填入 `http://127.0.0.1:1235/v1`；在外掛的設定頁選 llama-server、GGUF 與 mmproj。有請求才啟動 llama-server，用完關閉，把顯存留給 tela。

**自己開的 llama-server、LM Studio 等**

```
API 網址        http://127.0.0.1:8080/v1/chat/completions
API 模型名稱    （服務上的模型名稱）
額外請求參數    {"chat_template_kwargs": {"reasoning_effort": "off"}}
```

`reasoning_effort: off` 關閉思考，回應更快、不會把思考內容混進提示詞。

> 本地 LLM 與 tela 共用同一張 GPU。若自己常駐 llama-server，請注意兩邊的顯存總和。

---

## 執行引擎：serve 與 render

| 引擎 | 做法 | 適合 |
|---|---|---|
| **serve（預設）** | 啟動一次 `tela serve`，每個任務 `POST /render` | 批次、連續出片：只有第一個任務要等載入（約 15–20 秒） |
| render | 每個任務執行一次 `tela render` | 偶爾出一張、或想讓每次完全獨立 |

serve 模式下：
- 主模型、LoRA、文字編碼器、spark、顯存上限、額外參數都不變時沿用已載入的模型；有任何一項改變，下個任務自動重啟。
- 「設定」按「套用」時若 serve 載著舊設定且沒有任務在跑，會直接卸載。
- 取消生成中的任務會停止 serve（serve 沒有單一任務取消），下個任務自動重新載入。
- 關閉視窗、甚至程式意外結束，都會關閉 serve，不會留在背景佔顯存。

---

## 資料夾結構

```
H3Panel.pyw              主程式入口
pythonSetup.bat          第一次執行（純英文批次檔，呼叫 python_env_setup.py）
H3Panel.bat              之後每次開啟
python_env_setup.py      安裝 / 檢查 Python 與套件
requirements.txt         面板本體
requirements-subtitle*.txt  選用：字幕燒錄外掛的 Whisper 套件 / GPU 用 DLL
tools/get_python.ps1     沒有 Python 時下載官方安裝檔
h3panel/
  core.py                設定、語系、模型掃描、tela 指令組裝、serve 管理、任務佇列（不含介面）
  widgets.py             共用元件：拖曳、右鍵選單、檔案清單、LoRA 清單、生成表單、已存設定
  t8_bridge.py           T8 節點載入（ComfyUI 替身）與提示詞優化
  app.py                 主視窗：自動載入 tabs/
tabs/                    每個分頁一個 .py（ORDER 決定順序）
  tab_img.py  tab_t2v.py  tab_fl.py  tab_ref.py
  tab_queue.py  tab_settings.py  tab_tools.py
locales/                 zh-TW.json / zh-CN.json / en.json
plugins/                 你的其他腳本（.py / .pyw / .bat），「工具」分頁一鍵執行
  llama_on_demand.bat    llama.cpp 按需啟動代理（設定存在 llama_on_demand/llama_on_demand.json）
tela/bin/                放 tela.exe（不在 repo 內）
python/                  安裝程式建立的 Python（不在 repo 內）
data/                    settings.json、history.json、saved/、各分頁上次內容（不在 repo 內）
outputs/YYYYMMDD/        成品（不在 repo 內）
```

建議的 `.gitignore`：

```
python/
tela/
data/
outputs/
__pycache__/
```

---

## 擴充

**新增分頁**：在 `tabs/` 放 `tab_xxx.py`：

```python
ORDER = 80                 # 排序
TITLE_KEY = "tab_xxx"      # locales 裡的文字 key

def build(parent, app):    # parent：分頁 Frame；app：settings、t()、queue、status()、call_soon()
    ...
    return obj             # 有 save_state() 會在關閉時呼叫
```

**新增生成模式**：在 `h3panel/core.py` 的 `MODES`（表單欄位）與 `PRESETS`（採樣預設）加一組，再放一個三行的 tab 檔（照 `tab_t2v.py`）。

**新增語言**：複製 `locales/zh-TW.json` 改名（例如 `ja.json`）翻譯即可，設定頁自動列出；缺的條目顯示繁體。

**工作者執行緒更新介面**：用 `app.call_soon(fn)`，不要在背景執行緒直接呼叫 Tk。

---

## 常見問題

**`legacy POST /render is disabled (pass --allow-legacy-render to enable)`**
tela v0.5.18 起 serve 預設關閉舊介面。本程式會先看 `tela serve --help`，有這個參數就自動加上；沒列出但遇到這個錯誤時，自動帶參數重啟 serve 並重送一次。舊版 tela 不會被加上這個參數。

**`No mapping for the Unicode character exists in the target multi-byte code page`**
tela 在沒有主控台時改用系統字碼頁（Big5）輸出而失敗。本程式啟動時會建立一個隱藏的 UTF-8 主控台給 tela 使用（開啟時可能有黑色小視窗一閃而過），doctor 仍失敗時再改經 `chcp 65001` 執行。

**找到主模型 0 個**
確認模型資料夾是 ComfyUI 的 `models`（裡面有 `diffusion_models`）；按「檢查環境」會顯示偵測到的位置。主模型需大於 5 GB。

**檔名 / 資料夾有中文**
tela 讀不了中文路徑。本程式先用 Windows 8.3 短檔名（不產生檔案）；磁碟沒開短檔名時才建立硬連結（不佔空間、同一檔案固定同名），放在 `data/_ascii`（不同磁碟則在該磁碟根目錄 `_h3panel_ascii`）。

**拖曳沒有作用**
`tkinterdnd2` 沒裝在目前使用的 Python。重新執行 `pythonSetup.bat`。

**生成失敗但看不出原因**
「佇列與歷史」選那一筆 →「錯誤訊息」，會附 tela 最後 20 行輸出（例如顯存不足）。

---

## 版本紀錄

### 20270102.1

- 配合 tela v0.6.4：
  - 新分頁「MAGI2」：MAGI-2 482B 以文字或參考圖生成有聲影片，設定獨立於 H3；提示詞優化依 tela 的 MAGI-2 指南
  - 即時預覽改用新參數 `--preview-out`：每一步完成後播放目前整支影片的清楚動態畫面，取代字塊拼成的縮圖；tela 0.6.3 以下維持原本的預覽
  - 已對照 0.6.4 的參數與輸出格式，其他功能不需改設定
- 修正 `--quant text=…`：文字編碼器選用 4-bit 檔（NVFP4、INT4）時，不再送出與檔案不符的精度，由 tela 依檔案判斷；「文字編碼器精度」建議維持 `auto`

### 20270101.3

- 所有支援長片分窗的分頁（文生影片、多參考、Viggle 換人／編輯、MV、短劇）新增「接縫」（tela `--window-blend`）：`auto` 沿用原本設定；`warmup:步數:帶入幀數` 可選 4:5、3:5、2:5、1:5 或自行輸入，步數越少逐窗傳遞越少；`average` 完全不逐窗傳遞，長片越後面越走樣時用
- 短劇合併前先檢查尺寸：列出尺寸不同的影片，確認後刪除並以相同尺寸重新生成，完成後自動合併
- UI 更新：分頁可用滑鼠左右拖曳排序，順序自動儲存；在分頁上按右鍵可恢復預設。「潛空間接片」預設移到第 4 個
- 外掛「模型標籤」新增「生成設定」：把採樣預設與步數、比例尺寸、分窗、接縫、參考圖尺寸、放大、燈光、字幕整理成一行；畫面上的標籤太長時自動換行
- 燒好字幕的 MV 與短劇成品旁也會存 `.meta.json`，模型標籤外掛可直接讀取
- Bug 修正

### 20261231.3

- 短劇的系統提示改用正面近景、鏡頭固定，光幕置中並佔滿畫面寬度；字幕太長時自動縮小，維持在光幕範圍內
- 短劇跑完自動放大、燒字幕、輸出成品，手動選取範圍和整集都一樣；選取範圍的檔名帶句子編號
- 短劇新增「③ 重燒選取字幕」，與「④ 重新合併整集」一樣可在改字幕設定或台詞後重新輸出，不必重新生成
- MV 選幾窗試跑也會自動燒上對應時間的歌詞字幕
- 新分頁「短劇」：選台詞 CSV（編號、語氣、台詞）、分鏡 CSV（編號、畫面描述、角色）與分鏡圖、聲音、人物圖資料夾，依 `編號_角色` 的檔名自動配對，由每句的聲音驅動
- 短劇生成方式 `scene`：連續的台詞用一條分窗指令串成一支影片，同一角色連續說話時維持同一個鏡頭；手動選取的連續句子一律合成一支，整批生成時依「串接最長」分段；每一窗只送出該窗要用的人物圖與背景圖；`line`：一句一支，旁白以分鏡圖當第一幀
- 短劇人物圖檔名固定為 `角色名.png`；讀取專案與送出生成前會先列出缺少的人物圖
- 短劇背景圖共用：分鏡 CSV 裡場景描述相同的句子共用同一張背景圖；沒有背景圖時，場景直接由 CSV 的文字生成，不必先出圖
- 短劇的句子類型：對白由該角色對嘴；內心獨白閉口、聲音在畫面外；旁白帶入該句出場的人物，只有動作，聲音在畫面外；系統提示與章節也是畫面外聲音
- 短劇可選取幾句先試，也可按「加入佇列」生成所有未完成的句子；中斷後再按會從未完成處接著跑；每一句的鏡頭描述都能手動修改，單句重做後合併時會自動替換
- 短劇字幕：生成的影片不帶字幕；按「合併整集」時由 FFmpeg 用 CSV 台詞燒入（章節與系統提示置中），並另存 SRT，也可改為只存 SRT 或不加；可加背景音樂，有人聲時自動降低
- MV 與短劇新增「成片放大」（RelayVSR / SeedVR2）：固定先生成、再放大、最後才燒字幕，字幕依放大後的尺寸繪製；短劇逐段放大，做過的略過，中斷可續
- MV 素材分成「角色」與「場景」兩欄，都可放多張：角色後面指定男／女／動物（取代原本的歌手類型、歌手補充），場景接續同一串編號（男1、女2、動物3、景4、景5），每一窗固定對應 `<Subject N>`、`<Picture N>`；場景後面填用在哪幾窗（例：`1-8, 20`，留空＝自動輪換）；舊的設定自動轉換
- MV 角色與場景切換：每一窗只送出該窗要用的圖（tela `--ref 圖:w0-2`），整首仍是同一條分窗指令；自動模式在空景窗換人、換景
- MV 對唱：歌詞句首寫 `男1:`、`女2:`、`動物3:`（或只寫編號）、`男:`、`女:`、`合:` 自動換人，KTV 字幕依男藍、女粉、動物綠、合唱金色顯示；也可在表格逐窗指定。同框合唱為實驗功能
- MV 取景只用近景、中景與空景，拿掉容易變形的全身遠景；「只跳舞」改為中景，動作不再走位、轉圈，鏡頭不再拉遠
- MV 有放歌詞時，沒有歌詞的窗（前奏、間奏、尾奏）自動設為空景
- MV 舞台燈光由 4 種增加到 22 種（雷射、聚光燈、體育館燈海、賽博、雨夜、雪夜、櫻花、螢火蟲、海底、煙火、星空、極光、夕陽、月光、聖誕等）；歌曲大聲的段落自動換成較強的燈光
- KTV 字幕：歌詞檔每個字之間有空格時自動合併，字不再縮小
- 專案改採 MIT 授權（`LICENSE`）
- 提示詞優化改用 tela 官方指南（[skills/tela](https://github.com/sfumato-ai/tela/tree/main/skills/tela) 的 `models/minimax-h3.md`）：第一次使用時自動下載、每週更新，離線時沿用已下載的版本；文生影片也依指南改用六段式
- Viggle 換人 / 編輯與 H3 Image 的提示詞範本全部重寫

### 20261230.6

**MV 分頁**
- 新分頁「MV」：整首歌用同一條分窗指令生成對嘴 MV（`--window-frames N --window-overlap 22 --window-blend warmup:4:5`），由 tela 融合每個窗，不做影片拼接
  - 音樂照固定窗長切：124 / 141 / 294 / 362 幀，一列就是一窗，各自設定鏡頭、動作與提示詞
  - 自動偵測人聲停頓並寫進該窗提示詞（可加 LRC / SRT 歌詞對照），長間奏自動改成「只跳舞」
  - 可連續排入多首歌或多個版本，在佇列調整先後；每首完成後用自己的歌曲與歌詞輸出
  - 可先選幾窗試跑；沒有歌詞、也沒有分開的人聲檔時，tela 直出的影片就是成品，不另存檔
  - 歌詞字幕：放 LRC / SRT 會自動輸出 KTV 字幕版（兩行輪流、逐字變色；支援 `<mm:ss.xx>` 逐字時間），也可選一般字幕；改字幕不用重新生成影片
  - 用純人聲檔對嘴時，自動換上完整歌曲
  - 舞台燈光：disco／concert／neon／warm，自動寫進每一窗的提示詞；off 則照場景圖原本的光
  - 提示詞方式：auto 自動寫每一窗的鏡頭與動作；custom 使用自己寫的內容，`||` 分段自動一段配一窗（窗比段多時沿用最後一段，與 tela 相同）
    - 只寫 `[Shot 1] …`：鏡頭內容一字不動，面板補上頭尾的人物、場景、音訊定義
    - 完整六段：照用；沒寫到 `<Audio 1>` 時只補上音訊定義

**tela 與音樂驅動**
- 配合 tela v0.6.2 – v0.6.3：
  - LoRA 新增「條件」欄（tela 0.6.3）：`sigma=0.76..1.0` 只在指定步驟生效、`blocks=0..41` 只套用指定層；同一個 LoRA 可用不同條件加兩次
  - 已對照 tela 0.6.2 重寫的 `tela serve`：`/health`、`/free`、`/v1/videos`、`/render` 介面相容，不需改設定
- 多參考的音樂驅動／對嘴：放「參考音訊」、音訊選 forced，秒數填 0 會跟著歌曲長度；分窗時影片不會超過音檔，避免後段聲音錯位
- 長片分窗新增 192 幀（8 秒）

**生圖、分鏡與佇列**
- 修正「框選細部範圍」重畫後取景跑掉（框頭部卻變成半張臉或拉到胸口）：改用 `--canvas` ＋ 低 `--denoise` 就地細化，構圖不變；結果與框選內容不符時自動保留原裁切
- 修正動物毛色跑掉（白貓變虎斑）：不再從動物照片自動讀配色；背景雜亂的照片也不讀，避免把地板、家具當成主體顏色；動物樣板不再提斑紋與項圈，單色毛維持單色
- 框選視窗改為顯示右鍵點選的那張；框出的細部預設「新增一張」，不再蓋掉原視角，也可指定換掉哪一張
- 生圖分頁新增 RefMod 欄與強度（`--refmod`）：可以只用 RefMod、不放參考圖；多參考分頁原本就能只用 RefMod，錯誤訊息一併寫清楚
- 佇列新增「▲ 上移」「▼ 下移」：調整等待中工作的先後，可多選一起移（執行中的不動）

### 20261229.2

- 多視角分鏡新增「（不使用）一般生圖」並設為預設：選它會把樣板從提示詞移除，並還原原本的比例與像素
- 多視角分鏡新增「環景 360°」：站在同一點看前、右、後、左四個方向＋俯瞰（7 視圖再加左前、右前）
- 多視角分鏡的大圖一律改為正面（武器為側面全長、場景為全景）
- 單張視角右鍵新增「指定細部範圍」：用滑鼠拖曳矩形框選，可直接裁切或重畫成高清特寫
- 生圖、Ideogram 分頁的比例可自行輸入（21:9、2.35:1…），也可直接填像素（1920x1080）；分鏡的「外形」同樣可輸入自訂比例
- 多視角分鏡改成三步：① 先把分鏡全部排進佇列（單個，或「名稱,描述」清單一次匯入）② 逐個預覽、單張調整 ③ 確認後才編成 RefMod（單個或全部）
- 生圖分頁會記住每個主模型各自的步數（例如 6 步或 8 步），切換模型自動帶出；步數欄填多少就跑多少，不必再切換採樣預設
- 「生成分鏡」的圖、單張視角、RefMod 還原預覽都放在面板資料夾的 `Temp`，不再混進成品資料夾（用「加入佇列」生成的仍存成品資料夾）；檔名一律 `temp_` 開頭，「清除 Temp」只刪這種檔案，不影響已編成的 RefMod
- 單張視角：單擊剔除、右鍵重新生成（以同一組其他視角為參考）、換成自己的圖、還原上一張
- 版型統一成 7 視圖（1 大 6 小）或 5 視圖（1 大 4 小），類型：人物、人物表情、變身英雄（全罩頭盔皮套）、機甲／機器人（全身＋半身四方向）、四腳動物、鳥類、雙足恐龍、四足恐龍、一般物件、可開關物件（冰箱、衣櫃、寶箱，含打開的樣子）、車輛、武器、場景
- 新增「風格」：跟隨參考圖／描述、日系動漫、3D 國漫、美式卡通、水墨古風、遊戲 CG、賽博龐克、黑客科技、寫實；會記住選擇，單張重新生成沿用同一風格
- 機甲／人物單張可右鍵「裁成上半身」；機甲半身若畫成全身會自動裁切
- 新增「配色」：留空時自動從參考圖讀出主色寫進提示詞；排入佇列時顯示目前的模型、步數與配色
- 所有生成分頁新增「清空提示詞」（可用「還原原文」找回）；新分鏡完成後自動切換預覽
- 新增「外形」：自動／寬／方／高，每一格都用貼合物體的同一個比例；舊版樣板生成的分鏡圖不再列入預覽，圖檔仍在 output
- 生圖分頁新增「一鍵多視角 RefMod」：寫角色設定、填名稱、選 2 / 4 / 8 / 16 MP，H3 Image 生成大頭＋多視角後自動切圖並編成 RefMod（模型、LoRA、步數沿用分頁設定，比例自動）
- 多視角樣板依類型分開：人物、走獸／貓狗、飛禽、道具、寶箱、車輛、武器、場景，各有自己的視角；人物以外可放參考圖，一鍵時原圖也會一起編進 RefMod；人物版型依文字設計原創角色
- 新增「從圖片讀提示詞」：讀取 ComfyUI、A1111、tela 圖片內嵌的提示詞
- RefMod 編譯分頁新增「批次編譯」：選一個圖片資料夾，每張圖自動編成一個與檔名同名的 RefMod，不限圖片來源；可把 `A_1.png` 這類同名附圖併入 `A.png`，已編過的自動略過，可停止後接續
- 生成完成後可在輸出檔旁邊另存同名 `.txt`：模型、LoRA 強度、seed、尺寸與完整提示詞，方便分享（設定分頁「提示詞清單 TXT」勾選，預設開啟）；放大後的影片沿用原片的清單
- 外掛 tela_video_viewer：刪除影片時同名 TXT 一起移到資源回收筒

### 20261228

- 新增外掛 `plugins/tela_video_viewer.pyw`（獨立工具，「工具」分頁啟動）：讀取整個 output 資料夾的影片，顯示內嵌的模型、LoRA 與完整提示詞，可搜尋，並用 ffmpeg 在視窗內播放
  - 長影片播放時，提示詞自動捲到目前的 `||` 分段 / `[Shot]`；雙擊段落可跳到該時間
  - 可刪除效果不好的影片：MP4 與同名 JSON 一起移到資源回收筒，接著播放下一支
- 修正 SeedVR2 放大一直失敗：指令帶上設定的模型資料夾，送出前檢查模型與 VAE（需 Comfy-Org 版），並顯示 tela 的錯誤原因
- SeedVR2 放大長片時主記憶體不足會自動切段放大、淡化接合，保留原本的幀數、聲音與內嵌提示詞
- 放大任務也有預覽視窗：完成一段就顯示原片與放大後的左右對照
- 生成後放大選 SeedVR2 時，影片先存檔再另排放大任務
- 生圖與 Ideogram 4.6 分頁新增「多視角分鏡」樣板：依文字設定，一張圖生成角色八視角或七格（特寫、表情、三視圖），生成後自動切成單張並在分頁內預覽；RefMod 編譯分頁可直接「載入分鏡」編成 RefMod，並可預覽素材與已編譯的 RefMod 內容（快速預覽／高清還原）
- 外掛 tela_model_tag：模型標籤可勾選「外側」，加高畫布放在畫面之外
- 外掛 tela_model_tag：修正「最多行數」設 0 時長提示詞沒有顯示；全部行數放不下時自動縮小文字、加寬側欄

### 20261226

配合 tela v0.6.0 – v0.6.1：
- 文生影片、首尾幀、多參考新增「保留潛空間」：用 `--decode off` 輸出 `.safetensors`，再自動以 `tela decode` 轉成 mp4，兩個檔案都保留
- 續接（`--extend`）可直接放潛空間 `.safetensors`：不經 VAE 來回編碼，尺寸自動沿用，沿用幀數 0 = 結尾 39 幀
- 新分頁「潛空間接片」：多段 `.safetensors` 依序接合（1–64 段，重疊幀自動移除），一次解碼成 mp4，或接成新的 `.safetensors`
- 續接新增「取哪一段」（`:tail` / `:head`）：填了沿用幀數並往後接時，影片改為取結尾；舊版 tela 固定取開頭
- 新增「續接 / 接縫柔化」`--prefix-noise-aug`（0–0.5，建議 0.05–0.10），用於續接與 warmup 分窗
- 設定頁新增主記憶體上限 `--ram-budget` 與主模型駐留 `--residency`（auto / keep / park）
- 設定頁新增磁碟暫存位置 `--spill-dir`、GPU 使用率上限 `--gpu-limit`；顯存上限增加 6 / 8 / 12 GB
- 依 tela 0.6.1 文件修正：4 步採樣分窗改用 `warmup:2:5`；seed 0 視為隨機並記錄實際數值；參考影片無聲時 forced 自動改 generate；同名輸出自動加序號，不再被 tela 改名而找不到檔案
- CFG 大於 1 沒填負向提示詞、ControlNet 搭配二採時，加入佇列前就提示
- 首尾幀的「優化提示詞」改用 tela 官方寫法：1–3 句描述運鏡、動作銜接與環境聲，不寫 `<Picture 1>`、圖片對齊句與段落標題（設定選 T8 節點時仍用 T8 格式）
- 自動偵測官方 `install.ps1` 的安裝位置（`%LOCALAPPDATA%\tela\bin`）
- 以上潛空間、`:tail` / `:head`、接縫柔化需要 tela v0.6.0 以上；舊版 tela 的其他功能照常使用

### 20261225.1

- Viggle 換人 / 編輯新增「長片分窗」（auto / off / 124 / 141 / 226 / 294 / 362）：引導影片依窗切段生成後自動融合成一支，各窗共用同一段提示詞、seed 與解析度，不需要用 `||` 分段
  - auto：超過 15 秒才分窗，0.7MP 以下每窗 226 幀，0.98MP 每窗 141 幀；選數字時不受 15 秒限制，影片比窗長就分窗（短片跑高解析度可省 VRAM）
  - edit 用 `--window-blend warmup:4:5`，swap 用 `average`，重疊 22 幀；填了 `--pins` 時分窗固定送出 `--keyframe-until 0`（tela 限制）
  - 秒數上限由 60 秒放寬到 600 秒；「查看 tela 指令」會顯示窗數

Bug 修正
- 比例選 auto 時短邊設定沒有作用（固定送出 `--size 0.92mp`）：改為依參考圖 / 影片（首尾幀分頁依首幀）的長寬比套用所選短邊
- 提示詞很長時，tela 把提示詞寫進影片中繼資料可能超過 Windows 命令列上限，導致算完卻沒有檔案：過長時自動改存同名 `.json`
- 任務失敗時，tela 的錯誤訊息會被預覽文字擠掉：改為排在最前面，並顯示結束代碼
- ControlNet 沒有同時使用「延長」時，控制影片沒有傳給 tela
- 「查看 tela 指令」顯示實際的輸出格式與固定 seed，並註明隨機 seed 與 forced 自動改 generate 的情況
- 外掛 tela_model_tag、prompt_subtitle_burner：視窗大小不足時出現垂直 / 水平捲軸，視窗不超出螢幕
- `pythonSetup.bat` 可選擇安裝字幕燒錄外掛的 Whisper 套件與 GPU DLL

### 20261224

- 新增外掛 `plugins/prompt_subtitle_burner.pyw`（獨立工具，「工具」分頁啟動）：提示詞台詞轉 SRT、Whisper 對齊、AI 修正 / 翻譯、FFmpeg 燒錄字幕；`pythonSetup.bat` 會詢問是否安裝 Whisper 套件（選用，含 GPU 用的 cuBLAS / cuDNN）
- 介面：主模型、LoRA、RefMod 下拉選單改為固定寬度，採樣預設依最長選項加寬；欄位說明緊貼欄位並自動換行
- Viggle Remake edit 的提示詞優化改為重寫成單段英文指令，不再混雜原文
- 外掛 tela_model_tag：提示詞可放在畫面左側 / 右側（影片與圖片皆可，加寬畫布不蓋住畫面，側欄寬度可調）；左側設定欄可捲動，滑桿可直接輸入數值

### 20261221

- 新分頁「T8 提示詞」：⚙ T8 設定（節點資料夾、API 網址 / 模型 / Key、增強方式、語言，原本在設定頁）＋ MiniMax H3、H3 Image 兩個子分頁（T8 Prompt Studio 的 Python 介面版），含 T8 案例模板、色彩 / 創作者風格、分鏡導演、長片 || 分段、預覽完整請求（不送出），結果可一鍵套用到生成分頁的提示詞框
- 提示詞優化只走 API：移除 T8 節點內建的本地 GGUF / llama-server 設定，本地模型改由 llama_on_demand 外掛管理（⚙ T8 設定的「使用 llama_on_demand 外掛」自動填入網址）
- API 呼叫支援 http / https、本機 127.0.0.1 / 區網與外部 GPT、Gemini、Claude（OpenAI 相容端點）：網址自動補 `/chat/completions`（Gemini 的 `/v1beta/openai` 也正確）；外部 API 必填 Key 與模型；`chat_template_kwargs` 只送本機；GPT-5 / o 系列自動改用 `max_completion_tokens`，服務拒絕的參數自動移除重試
- 「SelfLift 潛空間放大」改名為「二採（SelfLift）」，預設 off（不二採）
- 介面：加入佇列、停止 tela、釋放 VRAM、查看 tela 指令、重設表單統一放在視窗最下方固定列，所有分頁共用；分頁內容過長（展開生成設定）時改為捲動，底部列與分頁標籤固定不動
- 「釋放 VRAM」：tela 0.5.26 serve 用 `POST /free` 釋放顯存但保持待命，舊版 tela 則停止 serve
- 配合 tela v0.5.26：
  - 潛空間放大新增 `refine`：同尺寸精修（`--latent-upscaler none:denoise=d`），可調精修強度
  - 多窗口長片也能用 3d-conv / lms 潛空間放大（自動改用 `:denoise` 精修，取代不支援窗口的 S1+S2 分段）
  - serve 閒置卸載改用 tela 內建 `--idle-unload-seconds`：只釋放顯存，下次請求自動重新載入，不用重啟 serve（舊版 tela 仍由面板停止 serve）

### 20261220

- 外掛 tela_model_tag：也能處理圖片（png / jpg / webp）；圖片可把 .meta.json 的提示詞放在最上方或最下方（自動換行，文字大小、最多行數、底框透明度可調，可選加高畫布不蓋住原圖）
- 視窗標題同時顯示 H3 Panel 與 tela 版本（換 tela.exe 存檔後自動更新）
- 生圖（H3 Image）採樣改為「H3 Image 6 步（預設）」與「自訂步數」，移除標準 32 步
- 生圖、Ideogram 4.6 的參考圖標示為選填，不放就是文生圖；Ideogram 角色設定表也可純文字生成
- 介面修正：設定頁欄位被長說明擠掉的問題（說明改為自動換行）；各分頁的參考圖 / RefMod 清單不再留大片空白，多出的高度給提示詞框；放大分頁版面整理

### 20261219

- 配合 tela v0.5.24 – v0.5.25：
  - Spectral Tracing 新增 `speed`（`--spectral speed`：參考圖與引導影片在前幾步也一起縮小，比 `on` 再快約 7–10%）
  - 設定頁新增 MP4 編碼器 `--video-codec libx264|h264_nvenc|auto` 與編碼速度 `--video-preset`（NVENC 建議 p4），`tela render` 與 `tela serve` 都適用
  - 設定頁新增 CUDA Graph（`--cuda-graph auto`，預設 auto，與 Tela-H3-Studio 相同）
  - 「原生 25 步」改用 LiteCa 步數快取（`--step-cache liteca`）
  - 潛空間放大新增 `refvsr`：TaoMate-RefVSR 2K 放大（`--latent-upscaler <upsampler>:x2`），自動加入 adapter LoRA
  - Ideogram 分頁新增 `inpaint` 遮罩局部重畫（`--canvas` 原圖＋`--mask` 遮罩＋羽化＋`--denoise`）
  - Viggle Remake 指令與 Studio 一致（6 步 swap / edit 曲線、`--cuda-graph auto`）
- 每個生成分頁（含放大）在「加入佇列」旁、以及即時預覽視窗，都有「■ 停止 tela」：直接結束正在跑的 tela.exe，佇列中其他工作照常排隊
- 提示詞優化：每個分頁用自己專屬的提示詞格式（參考 Tela-H3-Studio）
  - 文生影片 / 首尾幀 / 參考圖：官方規範加上各路線專屬任務說明（T2VA、I2VA、FL2VA、L2VA、Ref2VA），以及時長節奏、`[Shot N]` 切鏡時間、對白只在有要求時才寫且固定 `(S1) says: <d>[Chinese] …</d>`、配樂沒要求就寫 N/A
  - 圖片：官方模式改用 H3-Image 靜態圖規範（含 inpaint 子模式，輸出語言跟隨你的筆記）
  - Viggle 換人「H3 六段式」：視覺模型一次分析角色圖與引導影片，程式組出官方六段式提示詞；引導影片改用依長度抽 6 / 9 / 12 格的時間順序拼圖
  - Viggle 編輯、Ideogram 各用途沿用專屬格式；配音分頁新增專屬格式（只描述聲音、動作音效與時間點，對白 / 配樂有要求才寫）

### 20261217

- 配合 tela v0.5.23：設定新增「Spectral Tracing 加速」（`--spectral on`，約快 1.2–1.3 倍）；遇到分窗、Remake、配音、續接、ControlNet、SelfLift、組合引導 / SLG 或不支援的採樣器時自動略過，並改用 `tela render` 執行
- 所有模型選單統一成同一個「打字篩選」元件（檢查點、LoRA、ControlNet、RefMod、Dial、放大模型、文字編碼器、T8 GGUF）：欄位直接打關鍵字，下方即時列出符合項目（不分大小寫，空白分隔多個關鍵字需全部符合），↑↓ 選、Enter 或點選確定；RefMod / Dial 清單下方可打字快速加入

### 20261216.2

- 配合 tela v0.5.22（設定頁新增，參考 Tela-H3-Studio 0.5.x 的對應選項）：
  - 即時預覽 `--preview on|auto|vae|linear|off` 與預覽幀率 `:fps=`（tela 0.5.22 TAEH3 動態預覽，缺檔自動下載 9.9 MB）
  - 影片 VAE 解碼精度 `--quant vae-video-dec=int8|fp16|int8:bf16|int4`（fp16 需 `minimax_h3_video_vae_fp16.safetensors`）
  - 文字編碼器精度 `--quant text=auto|int8|w4a8|w4a16|nvfp4a8|bf16`
  - `--refiner-residency host`（text refiner 放系統記憶體省顯存）
  - `--spark-reblock-reuse`：auto 時，4 步以下（AnyFlow2、pi-H3 等）又開分窗會自動加 `off`——tela 官方實測 `on` 會讓後面幾窗主體消失
- 修正長片秒數上限：原本幀數表只到 1450 幀（60 秒），超過會被截斷（96 秒變 60 秒）；現在最長約 600 秒，秒數欄上限 60 → 600
- 超過約 27 秒（651 幀）沒開長片分窗時直接提示，不再送出必然失敗的單次長片
- 參考 Tela-H3-Studio v0.5.1 的「推理流派」，文生影片、首尾幀、多參考的採樣預設新增 6 種（獨立實作，參數相同）：
  - LightX2V 8步（首推，FL2VA 主力）：Euler 8 步、Shift 6/3、Turbo LoRA
  - AnyFlow2 4步：Euler 4 步、Shift 12/3、AnyFlow 2.0 LoRA（依子模式自動找 ref2va / t2va 版）
  - Pika Flex 6步：LCM 6 步曲線、Pika LoRA
  - CZX 15步：不掛 LoRA，15 步漸進 Sigma 曲線＋Spark 保護（tau 1.3、warmup 0.2、min-rows 12288）
  - 原生 25步：不掛 LoRA，Euler 25 步＋TeaCache（不能搭 ControlNet）
  - pi-H3 4步：pi-H3 DWD 轉接器＋piflow 4 步，免 VAE 解碼；只限 INT8 檢查點、單次直出、不能掛其他 LoRA
- 長片提示詞增強（預設 auto）：照 T8 Prompt Studio 的做法，透過 T8 節點逐窗各寫一段（帶入前面各窗摘要與上一窗結尾狀態、subject_definitions 每段沿用第 1 段），再用 `||` 接起來，段數＝實際分窗數；設定「影片提示詞增強方式」另可選 official（MiniMax-H3 官方寫法 base-en / ref-en 一次寫完並驗證）或 t8（一次寫完不分段）
- 提示詞增強：預設關閉思考模式（`enable_thinking: false`，額外參數 JSON 可覆寫）；請求逾時 180→900 秒；內建 llama-server 的 context 16384→32768；回傳空白時顯示 finish_reason 與 token 用量
- 預設改為 LightX2V 8步；原本的 Turbo 8步、標準 32步、tela 預設保留
- 提示詞增強：參考圖先縮到 1024 px 再送 LLM；HTTP 錯誤顯示伺服器回覆的原因

### 20261215

- 新分頁「Ideogram 4.6」（tela 0.5.21 的 Ideogram 4.6 dev）：文生圖、局部修改、2 圖換裝、角色三視圖換裝、換光線 / 場景、2–3 圖融合
  - 12 步 Euler、無 CFG；`--snapback` 自動判斷（局部修改開、換光線 / 融合關）；auto 比例時沿用第 1 張參考圖尺寸
  - 需要 `models/vae/flux2-vae.safetensors`、`models/text_encoders/qwen3vl_8b_int8_convrot.safetensors`（[ideogram-ai/Ideogram-4.6-dev-Comfy](https://huggingface.co/ideogram-ai/Ideogram-4.6-dev-Comfy)）
  - 專屬提示詞風格：「提示詞增強」依用途改用 Ideogram 寫法（自然英文句子、the first / second image、要出現的文字放引號、結尾寫明不變的部分）
  - 提示詞語言可切換：純英文／英文描述＋畫面中文字／全中文（Ideogram 4.6 支援中文排版）
  - H3 分頁不再列出 Ideogram 檢查點
- 提示詞增強：送給 LLM 的參考圖先縮到 1024 px JPEG（避免超過 context 被 400 拒絕）；HTTP 錯誤會顯示伺服器回覆的原因，Ideogram 分頁只列 Ideogram
- 配合 tela v0.5.21：
  - 新分頁「配音（Dub）」：`--dub`，影片畫面原封不動（`-c:v copy`），依提示詞生成同步的新聲音；可指定一段對白音檔保留（`--audio voice.wav:0.4s-2.8s`），也可只輸出 .wav
  - 文生影片、首尾幀、多參考新增「續接影片」：`--extend 片段[:幀數][:at=位置][:no-audio][:soft]`，硬鎖舊片的畫面與聲音再往下生成；比例 auto 時沿用舊片尺寸；硬鎖不能搭 SelfLift（要勾軟條件）
  - 組合引導 `--guidance`（zero-star / apg / tcfg / norm）與跳層引導 `--slg`：只在 CFG > 1 的「標準 32 步」有效，不能和分窗一起用，`--slg` 不能搭 ControlNet
  - 設定新增「輸出中繼資料」：`--metadata embed | sidecar | none`
  - 支援 Comfy-Org 未剪枝 H3 檢查點（`minimax_h3_{fl2va,ref2va}_{bf16,int8_convrot}`）；這類檢查點選 ControlNet 時會提示改用 pruned 版

### 20261214

- Viggle 換人 / 編輯不再少幀：裁切後的引導影片尾端複製最後一幀補到 tela 的 17k+5，生成後把輸出裁回原本幀數（長度、對白、聲音與原片一致；做法參考 Tela-H3-Studio v0.4.14）
- 新增 SelfLift 潛空間放大（tela 0.5.20 `--latent-upscaler`）：文生影片、首尾幀、多參考的「生成設定」可選 3d-conv / lms、x1.5 / x2；依總步數自動拆成 S1+S2（6→4+2、8→6+2）。模型放 `models/latent_upscale_models`（`minimax_h3_latent_upscaler_3d_conv_v1_*.safetensors`、`h3_upscaler_lms_v0.1*.safetensors`）。不能和分窗、Viggle 同時用；同時選了像素放大時，完成後自動排第二段 `--upscaler` 任務
- Dial 新增「第 1 個 Dial 加 :hold」（`--dial 名稱:強度:hold`）
- H3 Panel 自動啟動 llama_on_demand 時改開獨立的最小化 Console 視窗（同 `start "llama_on_demand" /min`），可直接看 llama-server 日誌
- llama_on_demand 可自訂監聽位址：127.0.0.1（只限本機）、0.0.0.0 或本機區網 IP（192.168.x.x），可設 API key；區網只開放 /v1 API，設定頁與管理功能只限本機。H3 Panel 也可把 T8 API 位址指向別台電腦的外掛（如 `http://192.168.1.20:1235/v1`），那台要自己先啟動；填指定 IP 時代理會同時監聽 127.0.0.1，本機設定頁照常可開
- 新增外掛 `plugins/llama_on_demand`（llama.cpp 按需啟動代理）：對外是 OpenAI 相容 API `http://127.0.0.1:1235/v1`，有請求才啟動 llama-server、用完關閉釋放顯存；網頁設定頁選 llama-server、GGUF、mmproj、上下文、GPU 層數。「工具」分頁執行 `llama_on_demand.bat`，或在「設定 → T8」按「使用 llama_on_demand 外掛」一鍵填好 API；優化提示詞時外掛沒在跑會自動啟動。每個模型可設「MoE→CPU %」：大型 MoE GGUF（如 Qwen 35B-A3B）把前 N% 層的專家權重留在系統記憶體（`--n-cpu-moe`，100% = `--cpu-moe`），層數自動從 GGUF 讀取

### 20261213

- 配合 tela v0.5.20：
  - 多參考 / 換人：新增「風格參考（只給提示詞）」→ `--ref 檔案:prompt`（只給 Qwen3-VL 看，不佔畫面與 DiT）；「參考圖尺寸」auto / match / max / 指定 MP（`--ref 圖:max` 等）
  - 文生影片、首尾幀、多參考：新增 ControlNet（`--controlnet 模型:強度:開始:結束 --control 深度/姿勢/Canny 影片或圖`；只支援 INT8 / BF16 主模型，不能和分窗同時用）
  - 生圖、文生影片、首尾幀、多參考：新增 Dial 調控向量（`--dial 名稱:強度`，models/dials）
  - 放大新增 `relayvsr:x4`（生成後放大選項）
- 長片分窗改為官方做法：窗長可選 124 / 141（官方）或 294 / 362（12 / 15 秒）、重疊 22、`--window-blend warmup:4:5`（有引導影片時 `average`）；秒數上限提高到 60 秒
- 用到放大、ControlNet、Dial、分窗的任務一律用 render 執行
- 「生成設定」折疊區：ControlNet、Dial、風格參考也收在裡面

### 20261211.1

- 支援 tela v0.5.19 的 2D / 3D 放大（`--upscaler`，需要 tela ≥ 0.5.19 與對應模型）：
  - 新增「放大」分頁：現有影片 / 圖片批次放大（`tela render -i <檔案> --upscaler …`），保留原 FPS 與聲音；可選 RelayVSR（`detail`、`interval`）、SeedVR2 3B / 7B（`quant=bf16`、`color-fix`）、倍率、`--vram-budget`
  - 每個生成分頁「生成設定」新增「放大（生成後）」：off / relayvsr:x2 / seedvr2:x2 / seedvr2-7b:x2，生成完自動卸載模型再放大；有選放大的任務一律用 render 執行
  - 模型：RelayVSR `relayvsr_x2_lightx2v_int8_convrot.safetensors` + `vae/relayvsr_flash_vae_x2_fp32.safetensors`；SeedVR2 `seedvr2_3b_int8_convrot.safetensors` 或 `seedvr2_7b_sharp_fp16.safetensors` + `vae/seedvr2_ema_vae_fp16.safetensors`（tela 會在模型資料夾自動尋找）
- 放大任務的 meta.json 記錄輸入檔、放大設定、完整 tela 指令
- Viggle 換人的「優化提示詞」改為 Tela-H3-Studio v0.4.8 的分析流程：
  1. FFmpeg 從引導影片（起始秒數起）抽 3 格畫面並排 → 視覺 LLM 回答「要換掉的是誰」（位置、衣著；單人鏡頭留空）
  2. 第 1 張參考圖 → 視覺 LLM 回答「換成誰」（外觀描述、真人 / 動漫 / 3D 卡通、是否為多視角角色表）
  3. 兩個答案填進換人範本（簡潔 / 官方 6 段）；你在提示詞框寫的內容會併入角色描述（只掛 RefMod 時就用它描述角色）
  - 本機 llama.cpp 一次啟動完成兩次分析；需要 mmproj（看圖）
- tela 幀數格線：裁切後依引導影片實際幀數把 `--frames` 修成不超過的 17k+5（修正「remake guide has 182 frames, 192 needed」）
- 預覽區裡的 tela 錯誤訊息會補進日誌與錯誤訊息
- README 註明 Tela-H3-Studio 來源

### 20261210.2

- 每個生成分頁：素材（檔案）與提示詞之外的選項收進可折疊的「生成設定」（記住開合；收合時顯示目前值摘要），素材清單與提示詞框更大
- 提示詞一律寫成 UTF-8 暫存 TXT，命令裡只出現 `--prompt @data/prompts/p_xxxx.txt`（「查看 tela 指令」也是）
- 新增即時預覽視窗：render 引擎時自動加 `--preview on`（`TELA_PREVIEW_PROTO=ansi`），tela 取樣中的低解析度畫面顯示在獨立的 `preview_window.pyw` 視窗（獨立程序，關掉不影響主程式與任務）；預設 700×440，會記住位置、大小、字級；設定 → 生成預覽視窗 可關閉。serve 引擎沒有預覽
- Viggle edit 不放參考圖時自動用引導影片第 1 幀當參考；新增「擷取首幀 → 生圖分頁」；swap / edit 選錯模型時自動切換；`--pins` 錯誤訊息講清楚數量與範圍
- Viggle 分頁可掛自己的 LoRA（不加 `--lora none`）
- Viggle 優化提示詞改用 Studio 的 swap / edit 系統提示（API 直接呼叫；本機自行啟動 llama-server，GGUF 只填檔名時會到 ComfyUI/models/LLM 找，帶 `-c 16384 -ngl 999 --jinja`，失敗時顯示 llama-server 日誌）
- Viggle 換人 / 編輯改為與 [Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio) v0.4.8 相同的流程（實測穩定）：
  - 第 1 步 FFmpeg 把引導影片置中裁切成輸出尺寸、對齊 24 fps（可選模糊原人物臉 / 全身），起始秒數與長度可設
  - 第 2 步 `tela render --quant dit=… --quant vae-video-dec=int8 --remake on --sampler euler --cfg 1.0 --knots <swap|edit> [--pins … --keyframe-until …] --ref 引導影片[:0.28mp] --ref 人物圖 --size WxH --pix-fmt yuv420p --prompt @UTF-8.txt`
  - 不帶任何 `--lora`；輸出尺寸走官方階梯（0.57 MP = 1024x576 / 576x1024）；引導解析度 auto（有 pins 或 ≤0.45 MP 用原尺寸）；音訊 auto（引導影片有聲音就 forced，否則 generate）
  - 換人提示詞可留空或只寫角色描述，自動套用 Studio 範本（concise / 官方 6 段，真人 / 動漫 / 3D 卡通）
- 新增 RefMod：「RefMod 編譯」分頁（`tela refmod`，存到 models/refmods）；多參考 / 換人與 Viggle 分頁可掛 RefMod 模組（`--refmod 名稱:強度`）
- 優化提示詞：Viggle 換人 / 編輯使用 Studio 的專用系統提示（API 模式直接呼叫；本機 llama.cpp 經 T8 節點並帶同樣規則）
- （已被 20261210.1 取代）Viggle 改用 `--preset viggle-remake`
- Viggle remake 一律以 `tela render` 執行（serve 模式下會先卸載 serve 釋放顯存）
- 提示詞一律寫成 UTF-8 TXT，以 `--prompt @檔案` 傳給 tela，避開 Big5 字碼頁錯誤；serve 遇到字碼頁錯誤時自動改用 render 重跑
- tela serve：純文字影片走 `/v1/videos`（顯示進度 %），有參考圖 / 導引影片 / 首尾幀的任務仍走 `/render`（`/v1` 不接受本機路徑）
- 預設組合對齊官方：Pika 6 步改 lcm / CFG 1.0，Turbo 8 步 CFG 1.0，「tela 預設」不再強加 CFG，標準 25 步改為官方 32 步（CFG 4.5、shift 6/3，圖片 3/3）
- 佇列：每列 ✕ 可單獨取消，選取不再被刷新清掉，支援 Delete 鍵
- 歷史紀錄：新增「全部清除」，可多選後一次刪除
- 視窗標題與 meta.json 加入 `panel_version`

## 授權與致謝

- 本專案程式碼採 [MIT 授權](LICENSE)。以下各項不屬於本專案，依各自的授權使用；MIT 只涵蓋本 repo 的程式碼。
- **tela** 屬 [sfumato-ai](https://github.com/sfumato-ai/tela)，採 Business Source License 1.1：個人非商業使用，以及營收與募資低於 100 萬美元者可免費使用，超過者需向其取得商業授權。本 repo 不散布 tela 執行檔，也不包含它的文件；提示詞優化用到的 [tela 指南](https://github.com/sfumato-ai/tela/tree/main/skills/tela)在需要時才從官方 GitHub 下載到 `data/guides/`。
- **T8 提示詞節點** 屬 [T8mars](https://github.com/T8mars/comfyui-minimax-h3-prompt-enhancer-T8)（All rights reserved）；本 repo 不包含、也不散布節點的任何程式碼或模板，請自行安裝並遵守其條款。
- **MiniMax-H3** 模型權重依各自發佈者的授權使用。
- **生成流程與參數以 tela 主程式的 CLI 為準**：Pika 6 步、Turbo 8 步、AnyFlow 2.0、Viggle Remake（`--remake on`、swap / edit knots、`--pins`、`--keyframe-until 0.9`）、分窗（`--window-overlap 22`、`warmup:4:5` / `average`）、`tela refmod`、`--preview` 都採用 [tela 官方](https://github.com/sfumato-ai/tela)文件與 preset 的數值。
- 以下是面板在 tela 之外加上的部分，參考自 panxxpan《[Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio/releases/)》：Viggle 引導影片先用 FFmpeg 裁切並轉 24 fps、片尾補幀、換人前由視覺 LLM 分析原片與參考圖、影片尺寸表、二採放大的步數分配表、`czx15` 採樣曲線。尺寸表、步數表與曲線的數值與它相同，其餘為獨立實作（Tkinter），不包含它的提示詞文字；該專案有自己的授權（禁止轉售）。
- 採樣預設（Turbo 8 步 sigma、Pika 6 步、幀數規則）參考自 FX-FeiHou《[H3-tela Studio](https://github.com/FX-FeiHou/H3-tela-Studio)》。
- ComfyUI 替身載入 T8 節點的方式，沿用 T8 Prompt Studio 的做法。

作者：**Claude**（Anthropic）
