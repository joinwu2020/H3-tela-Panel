# -*- coding: utf-8 -*-
"""Music video: the whole song in one windowed tela run (--window-frames N --window-overlap 22 --window-blend warmup:4:5).

The song is laid out in tela's own equal windows; every window gets its own part of the prompt (shot, action, where the voice
pauses) and tela blends the windows into each other. Nothing is joined afterwards: ffmpeg only puts the full song back
under the finished picture. Times are video frames at 24 fps. No drawing here (see mv_panel.py).
"""
from __future__ import annotations

import re
import subprocess
import uuid
from pathlib import Path

from . import core

FPS = core.FPS
HOP = 0.02                                                   # seconds per loudness value
SHOTS = ["close", "mid", "full", "dance", "scene"]           # close / mid / full sing; dance = no singing; scene = empty


# ---------------------------------------------------------------- listening to the song
def _run(cmd: list[str], **kw):
    return subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, creationflags=core.NOWIN, **kw)


def ffmpeg(s) -> str:
    exe = core._ff_tool("ffmpeg", s)
    if not exe:
        raise core.JobError("err_mv_ffmpeg")
    return exe


def loudness(path: str, s) -> list[float]:
    """RMS every 20 ms of the voice band (180-3400 Hz)."""
    import numpy as np
    r = _run([ffmpeg(s), "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", "8000",
              "-af", "highpass=f=180,lowpass=f=3400", "-f", "s16le", "-"], timeout=300)
    x = np.frombuffer(r.stdout[:len(r.stdout) // 2 * 2], dtype="<i2").astype("float32") / 32768
    n = int(8000 * HOP)
    if len(x) < n * 10:
        raise core.JobError("err_mv_audio")
    x = x[:len(x) // n * n].reshape(-1, n)
    return np.sqrt((x * x).mean(axis=1)).tolist()


def rests(env: list[float], shortest: float = 0.45) -> list[tuple[float, float]]:
    """Stretches without voice, in seconds. Works on a vocal track; a full mix rarely has any."""
    import numpy as np
    e = np.convolve(np.asarray(env), np.ones(3) / 3, "same")
    on = e > max(float(np.percentile(e, 95)) * 10 ** (-15 / 20), 0.004)
    runs, start = [], 0
    for i in range(1, len(on) + 1):
        if i == len(on) or on[i] != on[start]:
            runs.append([bool(on[start]), start, i])
            start = i
    # a click or a breath inside a pause is not singing
    quiet: list[list[float]] = []
    for voice, a, b in runs:
        if voice and (b - a) * HOP >= 0.12:
            continue
        if quiet and (a * HOP - quiet[-1][1]) < 1e-6:
            quiet[-1][1] = b * HOP
        else:
            quiet.append([a * HOP, b * HOP])
    return [(round(a, 2), round(b, 2)) for a, b in quiet if b - a >= shortest]


def lyric_text(path: str) -> str:
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "cp950", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeError:
            continue
    return ""


def lrc_offset(text: str) -> float:
    off = re.search(r"\[offset:\s*([+-]?\d+)", text, re.I)
    return int(off[1]) / 1000 if off else 0.0                 # a positive offset shows the lyrics earlier


def lyrics(path: str) -> list[tuple[float, str]]:
    """[(start in seconds, text)] of an .lrc or .srt file."""
    if not path or not Path(path).is_file():
        return []
    text = lyric_text(path)
    out = []
    if Path(path).suffix.lower() == ".srt":
        for m in re.finditer(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->[^\n]*\n(.*?)(?=\r?\n\s*\r?\n|\Z)", text, re.S):
            out.append((int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + float("0." + m[4]), " ".join(m[5].split())))
    else:
        off = lrc_offset(text)
        for line in text.splitlines():
            tags = re.findall(r"\[(\d+):(\d+(?:[.:]\d+)?)\]", line)
            words = re.sub(r"\[[^\]]*\]|<\d+:[\d.]+>", "", line).strip()
            out += [(max(0.0, int(a) * 60 + float(b.replace(":", ".")) - off), words) for a, b in tags if words]
    return sorted(out)


# ---------------------------------------------------------------- the windows
def grid(frames: int) -> int:
    return next((n for n in core.VALID_FRAMES if n >= frames), core.VALID_FRAMES[-1])


def windows(frames: int, win) -> list[tuple[int, int]]:
    """Frame ranges tela renders for --window-frames win --window-overlap 22."""
    w = int(win) if str(win).isdigit() else 0
    if not w or frames <= w:
        return [(0, frames)]
    starts = list(range(0, frames - w, (w - 22) // 17 * 17))
    return [(a, a + w) for a in [*starts, frames - w]]


def repeats(rows: list, n: int) -> bool:
    """tela moves the last window back to the end of the song: when it mostly covers the one before, both need the same action."""
    return n > 0 and rows[n - 1]["b"] - rows[n]["a"] > (rows[n]["b"] - rows[n]["a"]) / 2


def lay_out(m: dict, win) -> None:
    """One row per window. After a change of the window length every row takes over what was set for that time of the song."""
    old, kept = m.get("rows") or [], m.setdefault("kept", {})
    if old:
        kept[m["win"]] = old
    m["rows"], m["win"] = [], str(win)
    if str(win) in kept:                                       # back to a length used before: exactly as it was left
        m["rows"] = kept.pop(str(win))
        return
    for a, b in windows(grid(m["total"]), win):
        silent = sum(max(0, min(y, b / FPS) - max(x, a / FPS)) for x, y in m["rests"]) > 0.85 * (min(b, m["total"]) - a) / FPS
        row = {"a": a, "b": b, "shot": "dance" if silent else "mid", "act": "", "prompt": ""}
        shared = lambda r: min(b, r["b"]) - max(a, r["a"])  # noqa: E731
        near = max(old, key=shared, default=None)
        if near:
            told = [r for r in old if r["act"] and shared(r) >= min(b - a, r["b"] - r["a"]) / 2]
            row.update(shot=near["shot"], act=max(told, key=shared)["act"] if told else "")
        m["rows"].append(row)


def analyse(song: str, voice: str, lyric: str, win, s) -> dict:
    dur = core.probe_video(song, s)["duration"]
    if dur < 2:
        raise core.JobError("err_mv_audio")
    env = loudness(voice or song, s)
    m = {"total": int(dur * FPS), "rests": rests(env), "lines": lyrics(lyric), "rows": [], "film": {}}
    step = max(1, len(env) // 900)
    m["wave"] = [round(max(env[i:i + step]), 3) for i in range(0, len(env), step)]
    m["wave_dt"] = step * HOP
    lay_out(m, win)
    return m


# ---------------------------------------------------------------- prompts
WORDS = {"person": {"hand": "right hand", "hands": "hands"}, "animal": {"hand": "right front paw", "hands": "front paws"}}
FRAMING = {
    "close": "Medium close-up at eye level, the face and upper body of <Subject 1> filling the frame, whole face clearly visible.",
    "mid": "Eye-level medium shot from the front, <Subject 1> centered, whole face clearly visible.",
    "full": "Full-body shot at eye level, <Subject 1> centered with the whole body in frame, facing the camera.",
    "dance": "Full-body shot at eye level, <Subject 1> centered with the whole body in frame.",
    "scene": "Wide establishing shot of <Scene 1>, an empty set waiting for the performance.",
}
ACTIONS = {
    "close": ["sways the shoulders with the melody and lifts the {hand} to the chest",
              "tilts the head gently and reaches the {hand} toward the camera",
              "closes the eyes for a moment on a long note, then looks straight into the camera",
              "nods with the beat and lets a small smile grow"],
    "mid": ["sways the hips left and right on the beat, then points the {hand} up high",
            "rolls both {hands} around each other in front of the chest on the beat",
            "throws both {hands} outward on the strong note, body bouncing with the rhythm",
            "steps from side to side and waves the {hand} over the head"],
    "full": ["steps from side to side with the beat, both {hands} swinging loosely",
             "makes two quick steps forward and points the {hand} at the camera",
             "bounces on the beat and lifts both {hands} above the head"],
    "dance": ["dances freely to the rhythm, stepping left and right with both {hands} swinging",
              "turns once on the spot and lands facing the camera with both {hands} raised",
              "moves the shoulders and hips in time with the drums, {hand} sweeping across the body"],
    "scene": ["Light sweeps slowly across the room and reflections drift over the surfaces.",
              "Thin haze moves through the light and small details glint in time with the music."],
}
CAMERA = ["The camera pushes in slowly and slightly.", "The camera holds steady with a slight handheld breathing motion.",
          "The camera eases back slowly to the wider framing.", "The camera drifts slowly to one side."]
# stage light: what the set is dressed with, then what the light does (one line per window, in turn)
LIGHTS = {
    "disco": ("dressed for a disco party: dimmed room light, a slowly rotating mirror ball, small warm string lights, "
              "soft red, green and gold spotlights",
              ["Mirror-ball light dots drift over {who} and the set.", "Red, green and gold spotlights sweep across {who} on the beat.",
               "The string lights glow warmly behind {who} while mirror-ball dots glide over the walls."]),
    "concert": ("lit like a concert stage: dimmed room light, strong colored backlight, moving spotlight beams visible in thin haze",
                ["Moving spotlight beams cross behind {who} through the thin haze.", "The colored backlight pulses on the beat around {who}.",
                 "A bright spotlight stays on {who} while blue and magenta beams sweep across the set."]),
    "neon": ("lit for a night club: dimmed room light, glowing pink and cyan neon tubes, colored reflections on the surfaces",
             ["Pink and cyan neon light slides over {who} with the rhythm.", "The neon tubes flicker brighter on the beat and tint {who}.",
              "Colored neon reflections move over the surfaces around {who}."]),
    "warm": ("lit for an intimate ballad: dimmed room light, small warm string lights, a soft golden key light, gentle glowing bokeh",
             ["Soft golden light rests on {who}, warm bokeh glowing behind.", "The string lights shimmer slowly around {who}.",
              "The golden light grows a little brighter on {who} with the melody."]),
}
MOVE = {"close": "a medium close-up of the face and upper body", "mid": "a medium shot from the front",
        "full": "a full-body view", "dance": "a full-body view"}


def _pauses(quiet: list, a: float, b: float) -> str:
    """The silent moments between a and b (seconds of the song) as directions for the mouth."""
    size, found = b - a, []
    for x, y in quiet:
        x, y = max(x, a) - a, min(y, b) - a
        if y - x >= 0.5:
            found.append((x, y))
    num = lambda v: f"{max(0.5, round(v * 2) / 2):g}"  # noqa: E731
    if sum(y - x for x, y in found) > 0.85 * size:
        return "The voice is silent here; <Subject 1> keeps the mouth softly closed and moves with the music."
    say = lambda v: num(v) + (" second" if num(v) == "1" else " seconds")  # noqa: E731
    out = []
    for x, y in sorted(sorted(found, key=lambda p: p[0] - p[1])[:2]):
        if x < 0.2:
            out.append(f"The voice is silent at first and the mouth stays closed; about {say(y)} in the voice enters "
                       "and <Subject 1> opens the mouth wide.")
        elif y > size - 0.2:
            out.append(f"About {say(x)} in the voice stops; <Subject 1> closes the mouth and holds the pose.")
        else:
            out.append(f"About {say(x)} in the voice pauses; <Subject 1> closes the mouth, takes a short breath, "
                       "and opens it wide again when the voice returns.")
    return " ".join(out)


def _dot(text: str) -> str:
    text = " ".join(str(text or "").split())
    return text + ("" if not text or text[-1] in ".!?。！？" else ".")


def _act(m: dict, v: dict, n: int) -> str:
    """What happens in window n: the user's words, else two of the stock moves."""
    row = m["rows"][n]
    if row["act"].strip():
        return row["act"].strip()
    if repeats(m["rows"], n):
        if m["rows"][n - 1]["shot"] == row["shot"]:
            return _act(m, v, n - 1)
    animal, stock = v.get("singer_type") == "animal", ACTIONS[row["shot"]]
    text = stock[n % len(stock)]
    if row["shot"] != "scene":
        text += f"; next {'it' if animal else 'the singer'} {stock[(n + 1) % len(stock)]}"
    return text.format(**WORDS["animal" if animal else "person"])


def is_own(text: str) -> bool:
    """A finished prompt or shot descriptions, not just a remark on the style."""
    return "||" in text or "subject_definitions:" in text or bool(re.search(r"\[Shot \d", text))


def split(text) -> list[str]:
    return [p.strip() for p in str(text or "").split("||") if p.strip()]


def own_part(m: dict, n: int, v: dict) -> str:
    """What the user wrote for window n: in its own box, else (custom) part n of the prompt above; the last one repeats, as in tela."""
    parts = split(v.get("prompt")) if v.get("prompt_mode") == "custom" else []
    return m["rows"][n]["prompt"].strip() or (parts[min(n, len(parts) - 1)] if parts else "")


def for_song(text: str, sing: bool) -> str:
    """A six-section prompt written for something else: only what ties it to the song is added; the shots stay as they are."""
    if "<Audio 1>" in text:
        return text
    head, *rest = re.split(r"(?m)^(?=(?:subject_definitions|summary|retention_analysis|detailed_description|overall_soundscape|"
                           r"non_diegetic_music):)", text)
    out = [head] if head.strip() else []
    for sec in rest:
        if sec.startswith("retention_analysis:"):
            sec = sec.rstrip() + "\n" + AUDIO_KEPT[sing] + "\n\n"
        elif not sec.startswith(("overall_soundscape:", "non_diegetic_music:")):
            sec = sec.rstrip() + "\n\n"
        else:
            continue
        out.append(sec)
    return "".join(out) + "overall_soundscape:\n" + AUDIO_HEARD[sing] + "\n\nnon_diegetic_music:\nN/A"


AUDIO_KEPT = {True: "<Audio 1>: fully_copy, the lead vocal sung by <Subject 1>.", False: "<Audio 1>: fully_copy."}
AUDIO_HEARD = {True: "The singing voice of <Audio 1>, coming from <Subject 1>.", False: "The music of <Audio 1>."}


def beat(m: dict, n: int, v: dict) -> str:
    """The six-section prompt of window n."""
    row, last = m["rows"][n], n == len(m["rows"]) - 1
    mine = own_part(m, n, v)
    if "detailed_description:" in mine:
        return for_song(mine, row["shot"] in ("close", "mid", "full"))
    shot, words = row["shot"], WORDS.get(v.get("singer_type"), WORDS["person"])
    before = m["rows"][n - 1]["shot"] if n else ""
    pics, empty = v.get("pics") or [], shot == "scene"
    sing = shot in ("close", "mid", "full")
    who = "<Subject 1>: " + ("The singer in <Picture 1>, follow the reference picture exactly." if pics else "The singer.")
    note = v.get("singer_note") or ("It stands upright on its hind legs and performs like a pop singer."
                                    if v.get("singer_type") == "animal" else "")
    who += (" " + _dot(note)) if note else ""
    where = "<Scene 1>: " + ("The location in <Picture 2>, follow the reference picture exactly." if len(pics) > 1
                             else "" if v.get("scene_note") else "A concert stage with warm backlight and thin haze.")
    dress, beams = LIGHTS.get(v.get("light"), ("", []))
    if dress and where.endswith("."):
        where = f"{where[:-1]}, {dress}."
    elif dress:                                              # only the user's own words describe the set
        where += f"A set {dress}."
    where = (where + " " + _dot(v.get("scene_note"))).replace(":  ", ": ").rstrip()
    d = [FRAMING[shot]]
    if n and before != shot and not empty:
        d = [f"The camera glides smoothly into {MOVE[shot]}, the whole face of <Subject 1> clearly visible."]
    if beams:
        d.append(beams[n % len(beams)].format(who="<Scene 1>" if empty else "<Subject 1>"))
    act = _act(m, v, n)
    if empty:
        d.append(_dot(act))
    else:
        if n:
            d.append(f"<Subject 1> continues from the same spot, both {words['hands']} in front of the chest.")
        if sing:
            d.append("<Subject 1> sings to the camera, jaw and lips following every syllable of <Audio 1>, wide on the "
                     "loud notes and small on the soft ones.")
            d.append(_pauses(m["rests"], row["a"] / FPS, row["b"] / FPS))
        d.append(_dot(act) if "<Subject 1>" in act else ("While singing, " if sing else "") + "<Subject 1> " + _dot(act))
    d += [_dot(v.get("prompt")) if v.get("prompt_mode") != "custom" and not is_own(v.get("prompt") or "") else "", CAMERA[n // 2 % len(CAMERA)]]
    if not last and not empty:
        d.append(f"The movement ends with both {words['hands']} back in front of the chest.")
    shots = "[Shot 1] " + " ".join(z for z in d if z)
    if mine:                                                 # only the shots were written: word for word, between our definitions
        shots = mine if mine.startswith("[Shot") else "[Shot 1] " + mine
    verb = "sings <Audio 1>" if sing else "dances to <Audio 1>"
    text = ["subject_definitions:"] + ([] if empty else [who]) + [where, "", "summary:"]
    text.append("[reference generation] " + ("<Scene 1> with moving light, in time with <Audio 1>." if empty else
                f"<Subject 1> {verb} in <Scene 1>" + (", continuing the same performance." if n else ".")) + " No subtitles.")
    text += ["", "retention_analysis:"]
    if not empty:
        text.append("<Subject 1> (throughout [Shot 1]): " + ("fully_preserved from <Picture 1>" if pics else "fully_preserved")
                    + "; one single performer in frame.")
    text.append("<Scene 1> (throughout [Shot 1]): " + ("fully_preserved from <Picture 2>" if len(pics) > 1
                                                       else "consistent throughout")
                + (", with the stage lighting added." if dress else "."))
    text.append(AUDIO_KEPT[sing])
    text += ["", "detailed_description:", shots, "", "overall_soundscape:",
             AUDIO_HEARD[sing],
             "", "non_diegetic_music:", "N/A"]
    return "\n".join(text)


# ---------------------------------------------------------------- rendering
def cut_audio(src: str, start: int, frames: int, dst: Path, s) -> str:
    """Frames start … start + frames of the song, a moment longer than the picture (silence after the end of the song)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    a = start / FPS
    r = _run([ffmpeg(s), "-y", "-v", "error", "-i", src, "-vn", "-af",
              f"atrim=start={a:.5f},asetpts=PTS-STARTPTS,apad", "-t", f"{frames / FPS + 0.1:.4f}", "-ac", "2", "-ar", "44100",
              "-c:a", "pcm_s16le", str(dst)], timeout=300)
    if r.returncode or not dst.is_file():
        raise core.JobError("err_mv_audio")
    return str(dst)


def job_values(m: dict, first: int, last: int, v: dict, folder: Path, s) -> dict:
    """Values of the multi-ref form for windows first … last as one run (the whole song, or a few windows to try)."""
    if not v.get("pics") and not v.get("refmods"):
        raise core.JobError("err_mv_singer")
    a, b = m["rows"][first]["a"], m["rows"][last]["b"]
    wav = cut_audio(v.get("voice") or v["song"], a, b - a, folder / f"song_{a}_{b - a}.wav", s)
    out = {**core.default_values("ref"), **{k: v[k] for k in core.default_values("ref") if k in v}}
    out.update(prompt="\n||\n".join(beat(m, n, v) for n in range(first, last + 1)), audio_file=wav, audio="forced", video="",
               seconds=(b - a) / FPS, window=m["win"])
    return out


def ready(m: dict) -> bool:
    out = (m.get("film") or {}).get("out")
    return bool(out) and Path(out).is_file()


def needs_finish(v: dict) -> bool:
    """tela already puts the song under the picture. Another file is only made for lyrics on the picture, or when the
    singer was driven by a separate vocal track and the full song has to come back."""
    there = lambda k: bool(v.get(k)) and Path(v[k]).is_file()  # noqa: E731
    return there("voice") or (there("lyric") and v.get("subs") != "off")


def finish(m: dict, v: dict, dst: Path, s) -> None:
    """The finished video with the full song and, if there are lyrics, the subtitles. The video of tela stays as it is."""
    from . import ktv
    dst.parent.mkdir(parents=True, exist_ok=True)
    film, song = str(Path(m["film"]["out"]).resolve()), str(Path(v["song"]).resolve())
    subs, picture, work, sub = v.get("subs") or "ktv", ["-c:v", "copy"], dst.parent, None
    if subs != "off" and v.get("lyric") and Path(v["lyric"]).is_file():
        info = core.probe_video(film, s)
        lines = ktv.timed(v["lyric"], m["rests"], m["total"] / FPS)
        if not lines:
            raise core.JobError("err_mv_lyric")
        work = core.DATA / "mv"
        work.mkdir(parents=True, exist_ok=True)
        sub = work / f"lyrics_{uuid.uuid4().hex[:8]}.ass"        # a plain name: no escaping inside the filter
        sub.write_text(ktv.ass(lines, info["w"], info["h"], subs == "ktv"), encoding="utf-8")
        picture = ["-vf", f"ass={sub.name}", "-c:v", "libx264", "-crf", "14", "-preset", "medium", "-pix_fmt", "yuv420p"]
    r = _run([ffmpeg(s), "-y", "-v", "error", "-i", film, "-i", song, "-map", "0:v:0", "-map", "1:a:0", *picture,
              "-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart", str(dst.resolve())], cwd=str(work))
    if sub:
        sub.unlink(missing_ok=True)
    if r.returncode or not dst.is_file():
        dst.unlink(missing_ok=True)
        raise RuntimeError((r.stderr or b"").decode("utf-8", "replace")[-600:] or "ffmpeg")
