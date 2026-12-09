# H3 Panel · tela 控制台（Tkinter）

直接驅動 tela 的桌面控制台，不經過網頁後端。

## 兩種執行引擎（設定 → 執行引擎）

| 引擎 | 做法 | 適合 |
|---|---|---|
| **serve（預設）** | 啟動一次 `tela serve` 讓模型常駐，每個任務 POST `/render` | 批次、連續出片：只有第一個任務要等載入 |
| render | 每個任務跑一次 `tela render` | 偶爾出一張、或想讓每次都完全獨立 |

serve 模式下：
- 主模型、LoRA、文字編碼器、spark、顯存上限、額外參數都不變時，一直沿用已載入的模型；有任何一項改了，下個任務自動重啟 serve。
- 「設定」按「套用」時，若 serve 已載入舊設定且沒有任務在跑，會直接卸載，下個任務用新設定重新載入。
- 「佇列與歷史」可隨時按「卸載 tela（釋放顯存）」；也可在設定填「閒置自動卸載」分鐘數。
- 取消正在生成的任務會停止 serve（tela serve 沒有單一任務取消），下個任務會自動重新載入。
- 關閉視窗會一併關閉 serve，不留背景程序。

## 安裝與啟動

1. 雙擊 **`安裝環境.bat`**（只需一次）。批次檔只負責找到一個 Python，其餘都由 `python_env_setup.py` 處理：
   - 依序找本資料夾的 `python\`、`py -3`、`python`；一個都沒有時，用 `tools/get_python.ps1` 下載官方 Python 3.12（python.org，失敗改華為雲鏡像）安裝到本資料夾 `python\`，不改系統 PATH。
   - 找到的 Python 版本太舊或沒有 tkinter（例如嵌入版）→ 自動改裝到 `python\` 再繼續。
   - 安裝 `requirements.txt` 的套件：`tkinterdnd2`（拖曳）、`numpy`、`pillow`、`requests`（提示詞優化）；官方 PyPI 失敗改清華鏡像。
   - 最後逐一驗證每個套件都能載入。
2. 之後雙擊 **`啟動H3Panel.bat`** 開啟。
3. 第一次先到「設定」填 tela.exe、模型資料夾，按「套用」→「檢查環境」。

另外需要 tela.exe 與 H3 模型（資料夾結構同 ComfyUI 的 `models`）。

## 資料夾結構

```
H3Panel.pyw            主程式入口
安裝環境.bat           第一次執行（純英文批次檔，呼叫下面的 py）
python_env_setup.py    安裝 / 檢查 Python 與套件
tools/get_python.ps1   沒有 Python 時下載官方安裝檔
啟動H3Panel.bat
h3panel/
  core.py              設定、語系、tela 指令組裝、任務佇列（沒有介面程式碼）
  widgets.py           共用元件：拖曳、右鍵複製貼上、檔案清單、表單
  app.py               主視窗：自動載入 tabs/ 裡的分頁
tabs/                  每個分頁一個 .py，主視窗依 ORDER 排序載入
  tab_img.py  tab_t2v.py  tab_fl.py  tab_ref.py
  tab_queue.py  tab_settings.py  tab_tools.py
locales/               介面文字：zh-TW.json / zh-CN.json / en.json
plugins/               放你的其他腳本，「工具」分頁一鍵執行
data/                  settings.json、history.json、各分頁上次填的內容
outputs/YYYYMMDD/      成品
```

## 分頁

| 分頁 | 內容 |
|---|---|
| 生圖 | 參考圖（可多張，依序 `<Picture 1>`…）、比例、MP、張數 |
| 文生影片 | 比例、短邊、秒數、聲音、分窗 |
| 首尾幀 | 首幀／尾幀（擇一即可）、比例（auto 跟隨首幀） |
| 多參考 / 換人 | 參考圖、參考影片、參考音訊、聲音（forced 用原片聲音） |
| 佇列與歷史 | 依序執行、即時 tela 日誌、取消；歷史可開啟、再跑一次、載回表單 |
| 設定 | tela.exe、模型／輸出資料夾、文字編碼器、顯存上限、spark、CRF、額外參數、語言 |
| 工具 | 執行 `plugins/` 裡的 .py / .pyw / .bat |

每個生成分頁都有：主模型、採樣預設（Turbo 8 步、Pika 6 步、標準 25 步、tela 預設）、多個 LoRA、提示詞、負向提示詞、種子，以及「查看 tela 指令」可以先確認實際要跑的命令。

### 多個 LoRA

- 按「＋ 加入 LoRA」可加任意多個，依序串接（tela 的 `--lora` 可重複）；↑ 調整順序、✕ 移除。
- 強度不設限，可直接輸入任何數值（例如滑桿類 LoRA 的 ±10，負值為反向）。tela 官方沒寫明上下限，效果請自行試。
- 模式：`auto`（預設；INT4/NVFP4 主模型自動用 branch）、`fold`、`branch`、`ref`（CodecOPSD 用）。INT4/NVFP4 主模型選 fold 會自動改成 branch。
- 採樣預設帶的 LoRA（例如 Turbo 8 步）排在最前；你加了同一個檔案時，以你填的強度與模式為準。
- 每次都會先送 `--lora none`，清掉 tela 自己 presets 裡的預設 LoRA，確保只用畫面上看到的這些。

## 操作便利

- **拖曳**：檔案拖到參考圖清單、單檔欄位、設定的路徑欄；`.txt` / `.md` 拖進提示詞會貼上內容。
- **複製貼上**：所有輸入框都有右鍵選單（剪下／複製／貼上／全選），Ctrl+A/C/V/X 在中文輸入法下也有效。
- 檔名或資料夾有中文時，自動建立英文名的硬連結給 tela 讀取（tela 讀不了中文路徑）。

## 已存設定（常用組合一鍵叫回）

每個生成分頁最上方的「已存設定」：

- **儲存**：把目前整個表單存成一個名字，包括提示詞、素材（參考圖／首尾幀／影片／音訊的路徑）、主模型、採樣預設、所有 LoRA 與強度、比例、秒數、種子…。名字欄空白時會詢問；同名會問是否覆蓋。
- **載入**：從下拉選單點選即載入；已經被移走或刪除的檔案會列出來提醒，其餘照常載入。
- **刪除**：刪掉目前選的那組。
- 存在 `data/saved/<分頁>.json`，可以直接備份或複製到別台電腦（檔案路徑要一致）。

另外，每個分頁關閉時的內容會自動保留，下次開啟接著用；「佇列與歷史」的「載回表單」也能把任何一次生成的完整設定叫回來。

## 素材資料夾（不再產生重複的 input 檔）

「設定 → 素材資料夾」指定後，所有選檔視窗都從這裡開。檔案**直接使用原本的位置**，不會複製到 input 資料夾，所以不會越堆越多。

tela 讀不了中文路徑：檔名或資料夾有中文時，先用 Windows 的 8.3 短檔名（純英文、不產生任何檔案）；磁碟沒開短檔名時，才建立一個**硬連結**（不佔空間，同一個檔案每次用同一個名字，不會重複），放在本程式的 `data/_ascii`（不同磁碟則在該磁碟根目錄的 `_h3panel_ascii`）。

## 提示詞優化（T8 節點）

每個生成分頁的提示詞下方有「**優化提示詞**」：

1. 先寫簡短描述（例如「白衣劍客雨夜竹林拔劍」），放好參考圖。
2. 按「優化提示詞」，程式把描述和參考圖交給 T8 節點，改寫成 H3 格式後直接放回提示詞框。
3. 不滿意按「還原原文」或 Ctrl+Z。

| 分頁 | 呼叫的 T8 節點 | 一起送出的參考資料 |
|---|---|---|
| 生圖 | MiniMax H3 Image（有參考圖 = 圖像編輯，沒有 = 文生圖） | 參考圖、比例 |
| 文生影片 | MiniMax H3（T2VA） | 秒數 |
| 首尾幀 | MiniMax H3（I2VA / L2VA / FL2VA，依放了哪幾張自動判斷） | 首幀、尾幀、秒數 |
| 多參考 / 換人 | MiniMax H3（Ref2VA） | 參考圖（最多 9 張）、秒數 |

設定在「設定 → 提示詞優化」：

- **T8 節點資料夾**：留空會自動找 `ComfyUI/custom_nodes/comfyui-minimax-h3-prompt-enhancer-T8`（由模型資料夾推算）。程式直接載入你 ComfyUI 裡的節點程式碼，不用開 ComfyUI 或 WebUI；節點 `git pull` 更新後重開本程式就是新版。
- **LLM 來源**
  - `api`：任何 OpenAI 相容網址。用 `llama_on_demand` 時填 `http://127.0.0.1:1235/v1/chat/completions`，模型名稱填它表格裡的名稱；LM Studio、llama-server 也可以。
  - `local`：用節點內建的本地 GGUF（`models/LLM` 裡的模型），由節點自己啟動 llama-server，用完自動卸載。需填 llama-server 路徑。
- 按「測試 T8 節點」確認有找到節點。

> T8 節點版權屬於 T8mars，請從[官方 repo](https://github.com/T8mars/comfyui-minimax-h3-prompt-enhancer-T8) 自行安裝並遵守其授權。本程式不包含節點的任何程式碼。

## 擴充

**新增分頁**：在 `tabs/` 放一個 `tab_xxx.py`：

```python
ORDER = 80                 # 排序
TITLE_KEY = "tab_xxx"      # locales 裡的文字 key

def build(parent, app):    # parent 是分頁 Frame；app 有 settings、t()、queue、status()
    ...
    return 物件            # 有 save_state() 會在關閉時呼叫
```

**新增生成模式**：在 `core.py` 的 `MODES` / `PRESETS` 加一組，再放一個三行的 tab 檔（照 `tab_t2v.py`）。

**新增語言**：複製 `locales/zh-TW.json` 改名（例如 `ja.json`）翻譯即可，設定頁會自動列出。缺的 key 會退回繁體中文。

## 說明

- 預設參數（Turbo 8 步 sigma、Pika 6 步、比例與 17k+5 幀規則）沿用 FX-FeiHou《H3-tela Studio》的設定。
