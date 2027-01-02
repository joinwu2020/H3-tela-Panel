# H3 Panel 2027-01-02

[繁體中文](README.md) | **English**

**A desktop console that drives [tela](https://github.com/sfumato-ai/tela) for MiniMax-H3 (Python + Tkinter)**

No ComfyUI to start, no web page to open. One window for images, text to video, first/last frame and multi-reference / character swap. Models stay loaded for batch work, and prompts can be rewritten in one click with the [T8 prompt node](https://github.com/T8mars/comfyui-minimax-h3-prompt-enhancer-T8) and a local llama.cpp model (Qwen4-35B-A3B works) or an online API.

> Author: **Claude** (Anthropic's AI assistant), designed and written step by step from the user's requirements.
> This project is not affiliated with sfumato-ai, MiniMax, T8mars or Anthropic.

---

## Contents

- [Features](#features)
- [Core downloads](#core-downloads)
- [Installation](#installation)
- [First-time setup](#first-time-setup)
- [Usage](#usage)
- [Prompt optimizer (T8 node + API / llama.cpp)](#prompt-optimizer-t8-node--api--llamacpp)
- [Engines: serve and render](#engines-serve-and-render)
- [Folder layout](#folder-layout)
- [Extending](#extending)
- [Troubleshooting](#troubleshooting)
- [Changelog](#changelog)
- [License and credits](#license-and-credits)

---

## Features

| | |
|---|---|
| **Calls tela directly** | No web backend in between; settings are read back after "Apply", so the next job always uses the new ones |
| **Models stay loaded** | Uses `tela serve` by default: checkpoint and LoRAs load once and every following job starts right away; it restarts only when a setting changes |
| **Four generation modes** | Image (H3-Image, several references), text to video (T2VA), first/last frame (I2VA / L2VA / FL2VA), multi-reference / swap (Ref2VA) |
| **Lip-synced MV** | A whole song in one tela run with a fixed window length; shot and action can be set per window, and tela blends the windows |
| **Drama** | Reads a lines CSV, voices and character pictures, renders the lines of one place as one windowed clip, then FFmpeg adds subtitles from the CSV and music and joins the episode |
| **Multiple LoRAs** | Any number in a chain, strength without limits (negative values work for slider LoRAs), modes auto / fold / branch / ref |
| **Prompt optimizer** | Sends a short description plus the reference pictures to the T8 node and puts the H3-format prompt back; works with any OpenAI-compatible API, local or online |
| **Saved setups** | Every tab can save its whole form (prompt, files, models, LoRAs, size) under a name and load it again |
| **Files used in place** | Point it at your input folder; nothing is copied or duplicated; non-ASCII paths are handled |
| **Queue and history** | Runs in order with live log, cancel, reordering, failure reasons (with tela's last output), run again, load into form |
| **Drag & drop, copy & paste** | Drop files via tkinterdnd2; every input has a right-click menu, and Ctrl+C/V work with a Chinese IME active |
| **Languages** | Traditional Chinese / Simplified Chinese / English, all interface text in `locales/*.json` |
| **Tabs are plugins** | Every tab is one `.py` in `tabs/`, loaded automatically; `plugins/` holds your other scripts |

---

## Core downloads

### 1. tela (required)

The C++20 / CUDA inference engine for H3. Get the Windows build from **[tela Releases](https://github.com/sfumato-ai/tela/releases/)**, unpack it, and put the `bin` folder that holds `tela.exe` at `tela\bin\` inside this program (or set the path in Settings).

- In use with **tela v0.6.3** (RTX 5090 / sm_120).
- Since v0.5.18 `tela serve` disables the old `POST /render` by default; this program adds `--allow-legacy-render` by itself (see [Troubleshooting](#troubleshooting)).

### 2. H3 models (required)

Put them in ComfyUI's `models` folder (same layout as ComfyUI); it is detected automatically. The core set:

| Type | File | Folder | Source |
|---|---|---|---|
| Text encoder | `qwen3vl_32b_minimax_h3_int8_convrot.safetensors` (about 27 GB) | `text_encoders/` | [Comfy-Org/MiniMax-H3](https://huggingface.co/Comfy-Org/MiniMax-H3) |
| Video VAE | `minimax_h3_video_vae_int8_convrot.safetensors` | `vae/` | Comfy-Org/MiniMax-H3 |
| Audio VAE | `minimax_h3_audio_vae_fp32.safetensors` | `vae/` | Comfy-Org/MiniMax-H3 |
| Image VAE (Image tab) | `ostris_h3_image_vae_fp16.safetensors` | `vae/` | [ostris/ostris_h3_image_vae](https://huggingface.co/ostris/ostris_h3_image_vae) |
| Checkpoints (pick what you need) | Ref2VA / FL2VA / H3-Image in INT8, INT4 or NVFP4 (RTX 50 series) | `diffusion_models/` | Comfy-Org/MiniMax-H3, [sfumato-ai/MiniMax-H3-NVFP4](https://huggingface.co/sfumato-ai/MiniMax-H3-NVFP4), [sfumato-ai/MiniMax-H3-INT4](https://huggingface.co/sfumato-ai/MiniMax-H3-INT4) |
| Speed-up LoRAs (optional) | `pika_h3_flex_ref2va_v1_bf16`, `minimax_h3_fl2v_turbo_8step_…` and others | `loras/` | Comfy-Org/MiniMax-H3 |

Community merges (the Sulphur and 10Eros series, for example) work too: every file in `diffusion_models` larger than 5 GB whose name does not belong to another model family (flux, wan, ltx…) is listed.

### 3. T8 prompt node (for the prompt optimizer)

**[comfyui-minimax-h3-prompt-enhancer-T8](https://github.com/T8mars/comfyui-minimax-h3-prompt-enhancer-T8)** — install it into `ComfyUI/custom_nodes/` (`git clone` is enough). H3 Image prompts need 1.41 or later (1.45.0 tested). The node code is loaded directly; **ComfyUI does not have to run**.

### 4. llama.cpp (for a local LLM)

**[llama.cpp Releases](https://github.com/ggml-org/llama.cpp/releases)** — download the Windows CUDA build to get `llama-server.exe`.

### 5. Qwen4-35B-A3B GGUF (suggested local prompt model)

Put the GGUF and its matching `mmproj` (needed to see reference pictures) into `ComfyUI/models/LLM/`. Suggested settings are [below](#suggested-settings-for-qwen4-35b-a3b).

---

## Installation

Needs Windows 10/11, an NVIDIA GPU of an architecture tela supports, and a network connection for the first install.

1. Download this project (Code → Download ZIP, or `git clone`) to a path **without non-ASCII characters**, e.g. `C:\Users\you\Desktop\h3panel`.
2. Double-click **`pythonSetup.bat`** (once only):
   - It looks for `python\` in this folder, then `py -3`, then `python`. If none exists, it downloads the official **Python 3.12** into `python\` in this folder (the system PATH and ComfyUI's Python are not touched).
   - If the Python it finds is too old or has no tkinter (embedded builds, for example), it also installs its own into `python\`.
   - It installs `tkinterdnd2`, `numpy`, `pillow` and `requests` (falling back to a mirror when PyPI fails) and verifies each one.
   - It asks whether to install the Whisper packages for the subtitle plugin (optional; with an NVIDIA card it also offers the GPU DLLs, about 1.2 GB). Run it again later to add them.
3. From then on, start with **`H3Panel.bat`**.

> The batch files contain English only on purpose: cmd reads them in the system code page, and Chinese text inside would break the commands. All messages live in `python_env_setup.py`.

---

## First-time setup

Open the **Settings** tab. To switch the interface to English, set **Language** to `en` and restart.

| Field | Meaning |
|---|---|
| tela.exe | empty = look for `tela\bin\tela.exe`, `bin\tela.exe`, then PATH |
| Models folder | empty = detect (`TELA_MODELS` → the folder reported by `tela doctor` → common ComfyUI locations) |
| Output folder | empty = `outputs\` in this program, one folder per day |
| Input folder | where file dialogs open; files are used in place |
| Engine | `serve` (recommended) or `render` |
| Idle unload | minutes before an idle serve frees its VRAM, 0 = never |

Press **Apply**, then **Check environment**: it shows the tela path, the models folder, how many checkpoints and LoRAs were found, and the result of `tela doctor`.

---

## Usage

### Generation tabs

1. (Optional) load a favourite combination from "Saved setups".
2. Choose the checkpoint and the sampling preset.
3. Add LoRAs: "+ Add LoRA" adds as many as you like, ↑ changes the order.
4. Add files: drop them on the list or press "Add". Reference pictures become `<Picture 1>`, `<Picture 2>`… in order.
5. Write the prompt ("Optimize prompt" has T8 rewrite it).
6. Press **Add to queue ▶**. "Show tela command" shows what will actually be sent.

| Tab | Input | Main settings |
|---|---|---|
| Image | reference pictures (optional, up to 16) | ratio, 2/4/8/16 MP, number of images |
| Text to video | — | ratio, short side, seconds, sound, windows |
| First/last frame | first frame, last frame (either is enough, the same picture twice = loop) | ratio (auto follows the first frame), seconds |
| Multi-ref / swap | reference pictures, video, audio | sound (forced = original sound), windows |
| MV | character and set pictures (several possible), full song; optional vocal-only track and lyrics (LRC / SRT) | window length (124 / 141 / 294 / 362), ratio, short side, second-pass upscale; ① lay out windows → try a few → Add to queue for the whole song. Use a virtual singer of your own design |
| Drama | lines CSV, shots CSV, folders of shot (background) pictures, voices and character pictures; optional background music | rendering (scene / line), longest clip, common style, pause after a line, ratio, short side, episode subtitles |
| Viggle swap / edit | guide video (canvas), character picture (required for swap) | swap / edit, seconds (0 = whole clip, up to 600), windows for long clips, guide / output resolution, keyframe anchors `--pins` |

Frame counts are rounded to the `17k+5` H3 needs (24 fps).

**Viggle Remake** needs the `viggle_remake_swap_pruned_int8_convrot` / `viggle_remake_edit_pruned_int8_convrot` checkpoints ([Viggle/Viggle-Remake](https://huggingface.co/Viggle/Viggle-Remake)); the checkpoint follows when you switch between swap and edit. It always uses `--remake on`, euler, CFG 1 and the 6-step curve of each mode; the guide is sent reduced with `:0.28mp`; with 0 seconds the full length is read with ffprobe. In edit mode you can enter keyframe numbers (`--pins`) to anchor the picture.

### Drama sample

[![Drama sample](samples/drama/preview.jpg)](samples/drama)

[`samples/drama`](samples/drama) is a script of 10 lines that is ready to run: lines and shots CSV, a voice for every line, 3 character pictures, the steps and the [finished film](samples/drama/result.mp4) (44 seconds). It covers a chapter title, narration with 1 to 3 characters, dialogue, inner monologue, a system notice and a change of place; use its CSV files as a pattern for your own script.

1. In the "Drama" tab choose `lines.csv`, `shots.csv`, the voice folder `wave` and the character folder `roles`; leave the shot / background folder empty
2. Press "① Read", then "Add to queue"; subtitles and the result file follow by themselves

### Multiple LoRAs

- Chained in order (tela's `--lora` repeats); `--lora none` is sent first to clear tela's own default.
- Strength has **no limit**, ±10 or more is accepted (negative = reversed, for age / weight slider LoRAs and the like).
- Mode `auto`: tela decides for ordinary checkpoints (INT8 folds, no extra time); INT4 / NVFP4 checkpoints use `branch`.
- The LoRA of the sampling preset comes first; if you add the same file yourself, your strength wins.
- Avoid stacking several speed-up LoRAs (pika ref2va + pika fl2va + turbo, for example); they tend to disturb each other.

### Saved setups

At the top of every tab: **Save** stores the whole form under a name (prompt, file paths, checkpoint, preset, all LoRAs, size, seconds, seed); **Load** brings it back and lists files that have moved; **Delete** removes it. They live in `data/saved/<tab>.json`.

Each tab also keeps its contents when you close the program, and "Load into form" in Queue & history restores the complete settings of any earlier run.

### MAGI2 tab (optional)

Runs MAGI-2 482B with tela 0.6.4: video with sound from text or reference pictures, up to 8 s in one pass. Model, VRAM, RAM and quality are set in this tab and have nothing to do with the H3 settings; the LLM and the queue are shared.

Put all files into one folder (subfolders are searched too) and choose it under "MAGI-2 folder":

| File | Source |
|---|---|
| The whole model folder: [UD-EXL3-2.5](https://huggingface.co/sfumato-ai/MAGI-2-UD-EXL3-2.5) (170 GB) or [Dynamic-NVFP4](https://huggingface.co/sfumato-ai/MAGI-2-Dynamic-NVFP4) (280 GB, RTX 50 only) | sfumato-ai |
| `qwen3.5_27b_w4a8_int.safetensors` (18.3 GB) | [Alissonerdx/MAGI-2-ComfyUI](https://huggingface.co/Alissonerdx/MAGI-2-ComfyUI) |
| `tokenizer.json`, in a subfolder with `qwen35` in its name | [Qwen/Qwen3.5-27B](https://huggingface.co/Qwen/Qwen3.5-27B) |
| `model.safetensors`, in a subfolder `turbo-vaed` | [sand-ai/MAGI-2-TurboVAED](https://huggingface.co/sand-ai/MAGI-2-TurboVAED) |
| `wan2.2_vae.safetensors` (for reference pictures) | [Comfy-Org/Wan_2.2_ComfyUI_Repackaged](https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/tree/main/split_files/vae) |
| `ear_vae_44k.pyt` (turned into safetensors at first use) | [earlab/EAR_VAE](https://huggingface.co/earlab/EAR_VAE/tree/main/pretrained_weight) |

- Plain sentences work as a prompt; reference pictures are `@Image1`, `@Image2` in order. "Enhance" rewrites by tela's [MAGI-2 prompt guide](https://github.com/sfumato-ai/tela/blob/main/docs/MAGI2_PROMPT_GUIDE.md)
- The MAGI-2 licence allows non-commercial use only

### Settings record of each result (`.meta.json`)

Every finished video or image gets a `.meta.json` of the same name, e.g. `ref_170441_1566693740.mp4` → `ref_170441_1566693740.meta.json`:

| Field | Content |
|---|---|
| `checkpoint` / `lora` / `lora2` / `size` / `seconds` / `frames` / `seed` / `prompt` | same format as Tela Studio's meta (readable by tools such as `tela_model_tag.py`) |
| `loras` | all LoRAs: file, strength, mode |
| `params` | the form as it was (preset, file paths, ratio, seconds…) |
| `tela.serve_args` / `tela.render_request` | the start arguments and request actually sent to tela (plus `render_command` with the render engine) |
| `tela_version` / `engine` / `elapsed_s` | tela version, engine, total time |
| `result` | timing returned by tela (wall_ms, dit_ms, decode_ms…, depending on the version) |

### Queue & history

- Jobs run in order and show their stage (loading / generating) and elapsed time; when serve is silent for long, a heartbeat appears every 15 seconds.
- "▲ Up" / "▼ Down" reorder waiting jobs; "Cancel selected", "Cancel all", "Free VRAM".
- History: open, show in folder, run again (new seed), load into form, error (with tela's last 20 lines), delete.

---

## Prompt optimizer (T8 node + API / llama.cpp)

Every generation tab has **Optimize prompt** below the prompt: write a short description (e.g. "a swordsman in white draws his sword in a bamboo forest on a rainy night"), add the reference pictures and press it. The T8 node rewrites it in H3's native format (`subject_definitions` / `summary` / `detailed_description` …) and puts it back into the box. "↶ Restore" or Ctrl+Z brings your text back.

| Tab | T8 node used | Sent along |
|---|---|---|
| Image | MiniMax H3 Image (with references = image editing, without = text to image) | reference pictures, ratio |
| Text to video | MiniMax H3 (T2VA) | seconds |
| First/last frame | MiniMax H3 (I2VA / L2VA / FL2VA, depending on the frames given) | first frame, last frame |
| Multi-ref / swap | MiniMax H3 (Ref2VA) | reference pictures (up to 9) |

Settings are under "T8 Prompts → ⚙ T8 settings":

| Field | Meaning |
|---|---|
| T8 node folder | empty = `ComfyUI/custom_nodes/comfyui-minimax-h3-prompt-enhancer-T8`, derived from the models folder |
| API URL | any OpenAI-compatible address (`/chat/completions` is added): llama_on_demand, llama-server, LM Studio, or GPT / Gemini / Claude online |
| API model / API key | required for online APIs; the key can stay empty for local services |
| Extra request JSON | merged into every request |
| Output language / Rewrite | Chinese / English; strict / balanced / creative |

**Test T8 node** confirms that the node was found.

### Suggested settings for Qwen4-35B-A3B

**With the bundled llama_on_demand plugin (recommended):** press "Use the llama_on_demand plugin" in T8 settings; the address `http://127.0.0.1:1235/v1` is filled in. Choose llama-server, the GGUF and the mmproj on the plugin's page. It starts llama-server only when a request arrives and closes it afterwards, so the VRAM is free for tela.

**With your own llama-server, LM Studio etc.**

```
API URL              http://127.0.0.1:8080/v1/chat/completions
API model            (the model name on that service)
Extra request JSON   {"chat_template_kwargs": {"reasoning_effort": "off"}}
```

`reasoning_effort: off` switches thinking off: faster answers, and no reasoning text in the prompt.

> A local LLM shares the GPU with tela. If you keep a llama-server of your own running, watch the VRAM both use together.

---

## Engines: serve and render

| Engine | How | Good for |
|---|---|---|
| **serve (default)** | starts `tela serve` once and sends each job to it | batches and continuous work: only the first job waits for loading (about 15–20 seconds) |
| render | runs `tela render` for every job | a single picture now and then, or full isolation between runs |

With serve:
- Loaded models are reused while checkpoint, LoRAs, text encoder, spark, VRAM budget and extra arguments stay the same; any change restarts it for the next job.
- Pressing "Apply" in Settings unloads a serve that holds old settings when no job is running.
- Cancelling a running job stops serve (it cannot cancel a single job); the next job loads it again.
- Closing the window, or even a crash, closes serve as well; nothing stays behind in VRAM.

---

## Folder layout

```
H3Panel.pyw              program entry
pythonSetup.bat          first run: environment setup (calls python_env_setup.py)
H3Panel.bat              start the program
python_env_setup.py      installs / checks Python and packages
requirements.txt         the panel itself
requirements-subtitle*.txt  optional: Whisper packages / GPU DLLs for the subtitle plugin
tools/get_python.ps1     downloads the official installer when there is no Python
h3panel/
  core.py                settings, languages, model scan, tela commands, serve, job queue (no interface)
  widgets.py             shared parts: drag & drop, menus, file lists, LoRA list, forms, saved setups
  t8_bridge.py           loads the T8 node (ComfyUI stand-in) and runs the optimizer
  app.py                 main window: loads tabs/
tabs/                    one .py per tab (ORDER sets the order)
locales/                 zh-TW.json / zh-CN.json / en.json
plugins/                 your other scripts (.py / .pyw / .bat), started from the Tools tab
  llama_on_demand.bat    llama.cpp on-demand proxy (settings in llama_on_demand/llama_on_demand.json)
tela/bin/                tela.exe goes here (not in the repo)
python/                  Python made by the installer (not in the repo)
data/                    settings.json, history.json, saved/, last contents of each tab (not in the repo)
outputs/YYYYMMDD/        results (not in the repo)
```

---

## Extending

**A new tab**: put `tab_xxx.py` into `tabs/`:

```python
ORDER = 80                 # position
TITLE_KEY = "tab_xxx"      # text key in locales

def build(parent, app):    # parent: the tab's Frame; app: settings, t(), queue, status(), call_soon()
    ...
    return obj             # save_state(), if present, is called on closing
```

**A new generation mode**: add an entry to `MODES` (form fields) and `PRESETS` (sampling presets) in `h3panel/core.py`, then a three-line tab file (see `tab_t2v.py`).

**A new language**: copy `locales/en.json` under a new name (e.g. `ja.json`) and translate it; Settings lists it automatically, and missing entries fall back to Traditional Chinese.

**Updating the interface from a worker thread**: use `app.call_soon(fn)`; never call Tk directly from a background thread.

---

## Troubleshooting

**`legacy POST /render is disabled (pass --allow-legacy-render to enable)`**
Since tela v0.5.18 serve disables the old interface by default. This program checks `tela serve --help` and adds the switch when it exists; if the error still appears, it restarts serve with it and sends the job once more. Older tela versions never get this switch.

**`No mapping for the Unicode character exists in the target multi-byte code page`**
Without a console tela writes in the system code page and fails. This program creates a hidden UTF-8 console for tela at startup (a small black window may flash); if doctor still fails, it runs through `chcp 65001`.

**0 checkpoints found**
The models folder must be ComfyUI's `models` (the one that contains `diffusion_models`); "Check environment" shows the detected location. Checkpoints must be larger than 5 GB.

**Non-ASCII file or folder names**
tela cannot read them. This program uses Windows 8.3 short names first (no files created); only where short names are switched off does it make hard links (no extra space, the same name for the same file) in `data/_ascii`, or `_h3panel_ascii` at the root of another drive.

**Drag & drop does nothing**
`tkinterdnd2` is missing from the Python in use. Run `pythonSetup.bat` again.

**A job failed for no visible reason**
Select it in Queue & history → "Error": tela's last 20 lines are included (out of VRAM, for example).

---

## Changelog

### 20270102.1

- For tela v0.6.4:
  - New tab "MAGI2": video with sound from text or reference pictures with MAGI-2 482B, its settings apart from H3; prompts enhanced by tela's MAGI-2 guide
  - The live preview uses the new `--preview-out`: after every step it plays the whole film so far as a clear moving picture instead of a thumbnail made of characters; tela 0.6.3 and older keep the previous preview
  - Flags and output checked against 0.6.4, no other setting has to change
- Fixed `--quant text=…`: with a 4-bit text encoder file (NVFP4, INT4) a precision that does not match the file is no longer sent, tela reads it from the file; `auto` is recommended for the text encoder precision

### 20270101.3

- New "Seam" option (tela `--window-blend`) in every tab with long-clip windows (text to video, multi-ref, Viggle swap / edit, MV, Drama): `auto` keeps what the tab used before; `warmup:steps:frames` with 4:5, 3:5, 2:5, 1:5 or your own values, fewer steps pass less from window to window; `average` passes nothing on, for long clips that drift towards the end
- Drama: sizes are checked before joining; clips of another size are listed and, after a yes, deleted and rendered again in the common size, then the film is joined
- UI update: tabs can be dragged into any order, which is saved; right click a tab for the default order. "Latent join" is now the fourth by default
- Model tag plugin: new "生成設定" (render settings) option, one line with preset and steps, ratio and size, windows, seam, reference size, upscaling, light and subtitles; long tags on the picture are wrapped
- Finished MV and Drama films get a `.meta.json` too, so the model tag plugin can read them
- Bug fixes

### 20261231.3

- Drama: system notices are now a frontal close-up with a locked camera, the panel of light is centered and as wide as the frame; a long text is made smaller to stay inside it
- Drama: when the clips are finished, upscaling, subtitles and the result file follow by themselves, for selected lines and the whole script alike; the file of a selection carries the numbers of its lines
- Drama: "③ Subtitles of selection again" and "④ Join everything again" make the result anew after a change of the text or the subtitle setting, nothing is rendered twice
- MV: try-outs of a few windows get the lyrics of their part of the song as well
- New "Drama" tab: choose the lines CSV (label, tone, text), the shots CSV (label, picture description, characters) and the folders of shot pictures, voices and character pictures. Files are matched by their `number_character` name; the voice of every line drives the picture
- Drama rendering `scene`: neighbouring lines become one clip in a single windowed command, and one character speaking several lines in a row stays in one unbroken shot. Selected neighbouring lines always become one clip; the whole script is divided by "Longest clip"; every window only gets the character and background pictures it uses; `line`: one clip per line, the narrator starts from the shot picture
- Drama character pictures are named `<character>.png`; missing ones are listed when the project is read and again before anything is rendered
- Drama backgrounds are shared: lines whose shots CSV describes the same place use one background picture; without one the place is made straight from the words of the CSV
- Drama, kinds of lines: dialogue is lip-synced by its character; inner monologue keeps the lips closed with the voice off screen; under narration the characters of that line only act and the voice is off screen; system notices and chapter titles are off-screen voices too
- Drama: try a few selected lines first, or press "Add to queue" for all unfinished lines; after an interruption the same button goes on with what is missing. The shot of every line can be edited, and a line rendered again replaces its part when the episode is joined
- Drama subtitles: generated clips carry none. Joining lets FFmpeg burn in the text of the CSV (chapter and system texts centred) and also saves an SRT; SRT only or none can be chosen. Background music can be added and is lowered while somebody speaks
- MV and Drama: new "Final upscale" (RelayVSR / SeedVR2). The order is always generate, upscale, then burn in the subtitles, which are drawn for the upscaled size; Drama upscales clip by clip, skips finished ones and can be resumed
- MV: separate lists for characters and sets, several pictures each. Choose man / woman / animal behind a character (instead of the former singer type and note); the sets go on in the same count, and number N is `<Subject N>` and `<Picture N>` in every window. Give the windows of a set behind it (e.g. `1-8, 20`, empty = automatic); older setups are converted
- MV: changing characters and sets: every window only gets the pictures it uses (tela `--ref picture:w0-2`), and the song is still one windowed run; in automatic mode the change happens at windows without singer
- MV duets: the number of a character (`1:`, `2:`) or `M:`, `F:`, `Both:` at the start of a lyrics line changes the singer, and karaoke text is blue (men), pink (women), green (animals) or gold (both); the singer can also be set per window. Both singers in one picture is experimental
- MV: only close, medium and empty-set shots; the distant full-body shot, which deformed easily, is gone. "Dance only" is a medium shot, the moves stay on the spot and the camera no longer pulls back
- MV: with a lyrics file, windows without lyrics (intro, interlude, ending) become "Scene only" automatically
- MV: 22 stage lights instead of 4 (laser, spotlight, arena, cyber, rain, snow, sakura, firefly, ocean, fireworks, starry, aurora, sunset, moonlight, christmas and more); loud parts of the song get the stronger light
- Karaoke subtitles: spaces between every Chinese character in the lyrics are removed, so the text keeps its size
- The project is now under the MIT License (`LICENSE`)
- The prompt optimizer uses tela's official guide (`models/minimax-h3.md` in [skills/tela](https://github.com/sfumato-ai/tela/tree/main/skills/tela)): downloaded on first use, renewed weekly, and the saved copy is used offline; text to video now uses the six-section format too, as the guide says
- All prompt templates for Viggle swap / edit and H3 Image rewritten

### 20261230.6

**MV tab**
- New "MV" tab: a whole song becomes a lip-synced MV in one windowed command (`--window-frames N --window-overlap 22 --window-blend warmup:4:5`); tela blends the windows, no clips are joined
  - The music is laid out in fixed windows of 124 / 141 / 294 / 362 frames, one row per window, each with its own shot, action and prompt
  - Pauses in the voice are detected and written into the prompt of that window (LRC / SRT lyrics can be shown alongside); long interludes become "Dance only"
  - Several songs or versions can be queued and reordered; each one is exported with its own song and lyrics
  - Try a few windows first; without lyrics or a separate vocal track, tela's video is the final file and nothing else is written
  - Lyrics on video: an LRC / SRT file gives a karaoke version (two lines in turn, words fill with colour; word times `<mm:ss.xx>` are supported) or plain subtitles; changing them does not need a new render
  - With a vocal-only track for the lip sync, the full song is put back automatically
  - Stage light: disco / concert / neon / warm, written into the prompt of every window; off keeps the light of the scene picture
  - Prompt: auto writes shot and action of every window; custom uses your own text, one `||` part per window (with more windows than parts the last part repeats, as in tela)
    - Only `[Shot 1] …`: your shot text stays word for word, the panel adds the character, scene and audio definitions around it
    - A complete six-section prompt is used as it is; only the audio definitions are added if `<Audio 1>` is missing

**tela and music-driven video**
- For tela v0.6.2 – v0.6.3:
  - LoRAs have a new "When" field (tela 0.6.3): `sigma=0.76..1.0` limits a LoRA to certain steps, `blocks=0..41` to certain layers; the same LoRA can be added twice with different conditions
  - Checked against the rewritten `tela serve` of 0.6.2: `/health`, `/free`, `/v1/videos` and `/render` remain compatible, no settings to change
- Music-driven video / lip sync in Multi-ref: add a reference audio and set sound to forced; 0 seconds follows the length of the song. Windowed videos never run longer than the audio, so later parts stay in sync
- New window length of 192 frames (8 seconds)

**Images, view sheets and queue**
- Fixed: redrawing a selected detail lost its framing (a head became half a face, or the crop slid down to the chest). It now refines in place with `--canvas` and a low `--denoise`; if the result does not match the selection, the original crop is kept
- Fixed: animal coats changing colour (a white cat turning tabby). Colours are no longer read automatically from animal photos or from photos with a busy background, and the animal template no longer mentions markings or collars
- The selection window shows the view you right-clicked; a detail is added as a new view by default instead of replacing one, and you can choose which view to replace
- Image tab: RefMod field with strength (`--refmod`), so a RefMod alone works without a reference picture; Multi-ref already allowed this, and its error message now says so
- Queue: "▲ Up" / "▼ Down" move waiting jobs, several at once if selected (the running one stays)

### 20261229.2

- View sheets: new default "(none) ordinary image", which removes the template from the prompt and restores ratio and size
- View sheets: new "360° surroundings": front, right, back and left from one standpoint plus a view from above (7 views add front left and front right)
- The large picture of every sheet is now the front view (weapons: full side view, scenes: the whole scene)
- Right-click a view → select a detail by dragging a rectangle, then crop it or redraw it as a sharp close-up
- Image and Ideogram tabs accept any ratio (21:9, 2.35:1…) or pixels (1920x1080); the sheet's shape accepts custom ratios too
- View sheets in three steps: ① queue all sheets (one, or a list of "name, description") ② preview them and adjust single views ③ build the RefMods once you are happy (one or all)
- The Image tab remembers the step count of each checkpoint
- Sheets, single views and RefMod previews go to `Temp` in the panel folder with names starting with `temp_`; "Clear Temp" deletes only those and never touches finished RefMods
- Single views: click to drop, right-click to redraw from the other views, use your own picture, or go back
- Layouts are 7 views (1 large, 6 small) or 5 views (1 large, 4 small), for people, expressions, suited heroes, mecha / robots, four-legged animals, birds, two- and four-legged dinosaurs, objects, objects that open, vehicles, weapons and scenes
- New style choice (follow the reference, anime, 3D donghua, cartoon, ink, game CG, cyberpunk, tech, realistic), colours, and shape (auto / wide / square / tall)
- Mecha and people: right-click "crop to upper body"
- "Clear prompt" on all generation tabs
- Image tab: one-click multi-view RefMod: describe the character, give a name, choose 2 / 4 / 8 / 16 MP; the sheet is generated, cut and built into a RefMod
- Separate templates for people, animals, birds, props, chests, vehicles, weapons and scenes; all except people can use reference pictures, while people are designed as original characters from the text
- Read the prompt embedded in ComfyUI, A1111 and tela pictures
- RefMod tab: batch build from a folder, one RefMod per picture; `A_1.png` can be merged into `A.png`, finished ones are skipped, and it can be resumed
- Optional `.txt` next to each result with models, LoRA strengths, seed, size and prompt
- tela_video_viewer: deleting a video also moves its TXT to the recycle bin

### 20261228

- New plugin `tela_video_viewer.pyw`: browses all videos of the output folder with embedded models, LoRAs and prompt, search and playback via ffmpeg; the prompt scrolls to the current `||` part / `[Shot]`, and videos can be moved to the recycle bin
- Fixed SeedVR2 upscaling; long clips are split automatically when host RAM is short, and upscale jobs have a before / after preview
- Multi-view sheet templates in the Image and Ideogram tabs; the RefMod tab loads the views and previews RefMods
- tela_model_tag: labels can be placed outside the picture; long prompts shrink to fit

### 20261226

For tela v0.6.0 – v0.6.1:
- Keep the latent (`--decode off` → `.safetensors`, then decoded to mp4), and continue directly from a latent (`--extend`)
- New "Latent join" tab: 1–64 segments decoded once to mp4 or joined to a new latent
- `:tail` / `:head` for continuing, seam softening `--prefix-noise-aug`
- Settings for host RAM limit, DiT residency, spill folder and GPU duty limit
- Finds tela installed by the official `install.ps1`

### Earlier versions (summary)

The full notes are in the [Chinese README](README.md#版本紀錄).

| Version | Main changes |
|---|---|
| 20261225.1 | Viggle swap / edit in windows, up to 600 seconds |
| 20261225 | Fixes: short side with ratio auto, very long prompts, error messages, ControlNet input |
| 20261224 | New plugin `prompt_subtitle_burner.pyw` (prompt lines → SRT, Whisper alignment, burn-in); tela_model_tag side panel |
| 20261221 | "T8 Prompts" tab; optimizer uses an API only; "Free VRAM"; tela v0.5.26 (`refine`, windowed latent upscaling) |
| 20261220 | tela_model_tag for images; H3 Image 6 steps or custom; tela version in the title |
| 20261219 | tela v0.5.24 – v0.5.25: Spectral `speed`, NVENC, CUDA Graph, RefVSR, Ideogram inpaint; "Stop tela" button; a prompt format per tab |
| 20261217 | tela v0.5.23: Spectral Tracing; type-to-filter model menus |
| 20261216 – 20261216.2 | Six more sampling presets, prompts written per window, clips up to 600 seconds; tela v0.5.22 live preview and precision settings |
| 20261215 | Ideogram 4.6 tab; tela v0.5.21: Dub tab, `--extend`, guidance options |
| 20261214 | Latent upscaling; llama_on_demand plugin; Viggle keeps the exact frame count |
| 20261213 | tela v0.5.20: style references, ControlNet, Dials; official window settings |
| 20261211 – 20261211.1 | Upscale tab (RelayVSR / SeedVR2); Viggle prompt analysis |
| 20261210 – 20261210.2 | Viggle swap / edit, RefMod tab, live preview window, prompts passed as UTF-8 TXT |

---

## License and credits

- The code of this project is under the [MIT License](LICENSE). The items below are not part of it and keep their own licenses; MIT covers only the code in this repo.
- **tela** belongs to [sfumato-ai](https://github.com/sfumato-ai/tela) and is under the Business Source License 1.1: free for personal non-commercial use and for those below USD 1 million in revenue and funding; above that a commercial license from its owner is needed. This repo distributes neither the tela binary nor its documents; the [tela guide](https://github.com/sfumato-ai/tela/tree/main/skills/tela) used by the prompt optimizer is downloaded from its GitHub into `data/guides/` when needed.
- **The T8 prompt node** belongs to [T8mars](https://github.com/T8mars/comfyui-minimax-h3-prompt-enhancer-T8) (All rights reserved); this repo contains and distributes none of its code or templates. Install it yourself and follow its terms.
- **MiniMax-H3** weights are used under the licenses of their publishers.
- **Rendering follows the CLI of tela itself**: Pika 6 steps, Turbo 8 steps, AnyFlow 2.0, Viggle Remake (`--remake on`, swap / edit knots, `--pins`, `--keyframe-until 0.9`), context windows (`--window-overlap 22`, `warmup:4:5` / `average`), `tela refmod` and `--preview` use the values of the [official tela](https://github.com/sfumato-ai/tela) documents and presets.
- What the panel adds around tela, after panxxpan's [Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio/releases/): cropping the Viggle guide and converting it to 24 fps with FFmpeg, padding its end, the visual analysis of the source and the reference before a swap, the table of video sizes, the step split of the two-pass upscale and the `czx15` sampling curve. The values of the size table, the step split and the curve are the same; the rest is an independent implementation (Tkinter) without its prompt texts. That project has a license of its own (no resale).
- Sampling presets (Turbo 8-step sigmas, Pika 6 steps, frame rules) follow FX-FeiHou's [H3-tela Studio](https://github.com/FX-FeiHou/H3-tela-Studio).
- Loading the T8 node with a ComfyUI stand-in follows T8 Prompt Studio.

Author: **Claude** (Anthropic)
