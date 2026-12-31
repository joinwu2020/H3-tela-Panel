# 短劇範例 / Drama sample

10 句，涵蓋章節、旁白（1、2、3 人）、對白（3 個角色）、內心獨白、系統提示、換場景。文字與角色皆為原創。

| 檔案 | 內容 |
|---|---|
| `lines.csv` | 編號_角色、語氣、台詞 |
| `shots.csv` | 編號_角色、畫面描述、角色（多位以 `\|` 分隔；`<picture 1>` 是第一位） |

另外要自己準備：

- 聲音資料夾：`001_章節.wav` … `010_林風.wav`（wav / flac / mp3）
- 人物圖資料夾：`林風.png`、`蘇瑤.png`、`老掌櫃.png`
- 分鏡圖資料夾：不需要，場景由 `shots.csv` 的文字生成

`shots.csv` 的寫法：同一場景的描述要逐字相同，並放在句尾；對白與獨白寫 `Empty scene， background plate only， 場景`，每個場景至少要有一句這種背景句；描述內用全形逗號。

---

10 lines: chapter title, narration (1, 2 and 3 characters), dialogue (3 characters), inner monologue, system notice and a change of place. Text and characters are original.

Bring your own: one voice file per line (`001_章節.wav` …) and the character pictures `林風.png`, `蘇瑤.png`, `老掌櫃.png`. No shot pictures are needed, the places are made from the words of `shots.csv`.

In `shots.csv` the description of a place must be word for word the same in every line and stand at the end; dialogue and monologue lines are `Empty scene， background plate only， <place>`, and every place needs at least one such line; use full-width commas inside a description.
