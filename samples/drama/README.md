# 短劇範例 / Drama sample

![preview](preview.jpg)

成品影片 / Result: [result.mp4](result.mp4)（44 秒，只放在 GitHub，不在安裝包內 / only on GitHub, not in the release zip）

10 句，涵蓋章節、旁白（1、2、3 人）、對白、內心獨白、系統提示、換場景。文字與角色皆為原創；人物圖與聲音由 AI 生成。

| 檔案 | 內容 | 短劇分頁的欄位 |
|---|---|---|
| `lines.csv` | 編號_角色、語氣、台詞 | 台詞 CSV |
| `shots.csv` | 編號_角色、畫面描述、角色（多位以 `\|` 分隔；`<picture 1>` 是第一位） | 分鏡 CSV |
| `wave/` | 每句一個聲音檔，`001_章節.flac` … `010_林風.flac` | 聲音資料夾 |
| `roles/` | `林風.png`、`蘇瑤.png`、`老掌櫃.png`，檔名就是角色名 | 人物圖資料夾 |

## 跑法

1. 在「短劇」分頁依上表選好四個欄位；分鏡／背景圖資料夾留空，場景由 `shots.csv` 的文字生成
2. 按「① 讀取專案」，應顯示 10 句都可生成
3. 按下方「加入佇列」。跑完會自動燒字幕，成品在 `samples/drama/`，沒有字幕的原片在 `samples/drama/video/`

換成自己的劇本時，`shots.csv` 裡同一場景的描述要逐字相同，並放在句尾；對白與獨白寫 `Empty scene， background plate only， 場景`，每個場景至少要有一句這種背景句；描述內用全形逗號。

---

10 lines: chapter title, narration (1, 2 and 3 characters), dialogue, inner monologue, system notice and a change of place. Text and characters are original; the character pictures and voices were made with AI.

## How to run it

1. In the "Drama" tab choose `lines.csv`, `shots.csv`, the voice folder `wave/` and the character folder `roles/`. Leave the shot / background folder empty: the places are made from the words of `shots.csv`
2. Press "① Read": all 10 lines should be ready
3. Press "Add to queue". The subtitles are burned in by themselves; the result lies in `samples/drama/`, the clips without subtitles in `samples/drama/video/`

For a script of your own: in `shots.csv` the description of a place must be word for word the same in every line and stand at the end; dialogue and monologue lines are `Empty scene， background plate only， <place>`, and every place needs at least one such line; use full-width commas inside a description.
