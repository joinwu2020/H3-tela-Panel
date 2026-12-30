# -*- coding: utf-8 -*-
"""Music video: cut a song into segments, write the H3 prompt of each one, join the clips back onto the song.

No drawing here (see mv_panel.py). Every time is counted in video frames (24 fps): a clip is rendered a little longer than
its part of the song (tela needs 17k+5 frames) and cut back to the exact frame when joining, so nothing drifts.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from . import core

FPS = core.FPS
HOP = 0.02                                                   # seconds per loudness value
SHOTS = ["close", "mid", "full", "dance", "scene"]           # close / mid / full sing; dance = no singing; scene = empty
SEG_MAX = {"5.9": 141, "10.8": 260, "15.8": 379, "20.7": 498}  # 1-4 windows of 141 frames without waste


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


def lyrics(path: str) -> list[tuple[float, str]]:
    """[(start in seconds, text)] of an .lrc or .srt file."""
    if not path or not Path(path).is_file():
        return []
    raw = Path(path).read_bytes()
    text = ""
    for enc in ("utf-8-sig", "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "cp950", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeError:
            continue
    out = []
    if Path(path).suffix.lower() == ".srt":
        for m in re.finditer(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->[^\n]*\n(.*?)(?=\r?\n\s*\r?\n|\Z)", text, re.S):
            out.append((int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + float("0." + m[4]), " ".join(m[5].split())))
    else:
        off = re.search(r"\[offset:\s*([+-]?\d+)", text, re.I)
        off = int(off[1]) / 1000 if off else 0.0             # a positive offset shows the lyrics earlier
        for line in text.splitlines():
            tags = re.findall(r"\[(\d+):(\d+(?:[.:]\d+)?)\]", line)
            words = re.sub(r"\[[^\]]*\]|<\d+:[\d.]+>", "", line).strip()
            out += [(max(0.0, int(a) * 60 + float(b.replace(":", ".")) - off), words) for a, b in tags if words]
    return sorted(out)


# ---------------------------------------------------------------- cutting
def cuts(total: int, env: list[float], quiet: list, lines: list, longest: int) -> list[int]:
    """Start frames of the segments: in the pauses of the voice, else at a lyric line, else at the quietest moment."""
    end, hi = total / FPS, longest / FPS
    lo = hi * 0.4
    at = lambda a, b: max((a + b) / 2, b - 0.35)  # noqa: E731   shortly before the voice comes back
    # long instrumental parts become segments of their own
    hard = sorted({t for a, b in quiet if b - a >= 5 for t in (a + 0.2, b - 0.35) if 2 < t < end - 2})
    blocks = list(zip([0.0, *hard], [*hard, end]))
    out = []
    for t, stop in blocks:
        out.append(t)
        while stop - t > hi:
            a, b = t + lo, t + min(hi, stop - t - min(3.0, lo))
            cand = [(min(y - x, 1.5) * 10 + (at(x, y) - t) / hi * 9, at(x, y)) for x, y in quiet if a <= at(x, y) <= b]
            cand += [(3 + (x - 0.1 - t) / hi * 9, x - 0.1) for x, _ in lines if a <= x - 0.1 <= b]
            if not cand:
                i, j = int(a / HOP), max(int(a / HOP) + 1, int(b / HOP))
                part = env[i:j] or [0]
                cand = [(0, (i + part.index(min(part))) * HOP)]
            t = max(cand)[1]
            out.append(t)
    return sorted({round(t * FPS) for t in out})


def new_segment(start: int, shot: str = "mid") -> dict:
    return {"start": int(start), "shot": shot, "act": "", "prompt": "", "on": True, "out": "", "seed": 0,
            "r_start": -1, "r_frames": 0}


def span(m: dict, i: int) -> tuple[int, int]:
    segs = m["segs"]
    return segs[i]["start"], segs[i + 1]["start"] if i + 1 < len(segs) else m["total"]


def grid(frames: int) -> int:
    return next((n for n in core.VALID_FRAMES if n >= frames), core.VALID_FRAMES[-1])


def ready(m: dict, i: int) -> bool:
    """The rendered clip still covers this segment (the cut points may have been moved since)."""
    g, (a, b) = m["segs"][i], span(m, i)
    return bool(g["out"]) and g["r_start"] == a and b - a <= g["r_frames"] and Path(g["out"]).is_file()


def analyse(song: str, voice: str, lyric: str, longest: int, s) -> dict:
    dur = core.probe_video(song, s)["duration"]
    if dur < 2:
        raise core.JobError("err_mv_audio")
    total = int(dur * FPS)
    env = loudness(voice or song, s)
    quiet, lines = rests(env), lyrics(lyric)
    m = {"total": total, "rests": quiet, "lines": lines, "segs": []}
    step = max(1, len(env) // 900)
    m["wave"] = [round(max(env[i:i + step]), 3) for i in range(0, len(env), step)]
    m["wave_dt"] = step * HOP
    sing = 0
    for a in cuts(total, env, quiet, lines, longest):
        m["segs"].append(new_segment(a))
    for i, g in enumerate(m["segs"]):
        a, b = span(m, i)
        if sum(max(0, min(y, b / FPS) - max(x, a / FPS)) for x, y in quiet) > 0.85 * (b - a) / FPS:
            g["shot"] = "dance"
        else:
            g["shot"] = ("mid", "close")[sing % 2]
            sing += 1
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
CAMERA = ["The camera pushes in slowly and smoothly.", "The camera drifts slowly to the left.",
          "The camera holds steady with a slight handheld breathing motion.", "The camera drifts slowly to the right."]


def windows(frames: int, win) -> list[tuple[int, int]]:
    """Frame ranges tela renders for --window-frames win --window-overlap 22."""
    w = int(win) if str(win).isdigit() else 0
    if not w or frames <= w:
        return [(0, frames)]
    starts = list(range(0, frames - w, (w - 22) // 17 * 17))
    return [(a, a + w) for a in [*starts, frames - w]]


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


def prompt(m: dict, i: int, v: dict) -> str:
    """Six-section Ref2VA prompt, one beat per tela window. v = the values of the tab."""
    g = m["segs"][i]
    if g["prompt"].strip():
        return g["prompt"].strip()
    a, b = span(m, i)
    shot, words = g["shot"], WORDS.get(v.get("singer_type"), WORDS["person"])
    pics, empty = v.get("pics") or [], shot == "scene"
    sing = shot in ("close", "mid", "full")
    ranges = windows(grid(b - a), v.get("window"))
    own = [x.strip() for x in g["act"].split("||") if x.strip()]
    look = _dot(v.get("prompt"))
    who = "<Subject 1>: " + ("The singer in <Picture 1>, follow the reference picture exactly." if pics else "The singer.")
    who += (" " + _dot(v.get("singer_note"))) if v.get("singer_note") else ""
    k = 1 if empty else 2
    where = "<Scene 1>: " + (f"The location in <Picture {k}>, follow the reference picture exactly." if len(pics) > 1
                             else "" if v.get("scene_note") else "A concert stage with warm backlight and thin haze.")
    where = (where + " " + _dot(v.get("scene_note"))).replace(":  ", ": ").rstrip()
    beats = []
    for n, (x, y) in enumerate(ranges):
        first, last = n == 0, n == len(ranges) - 1
        act = own[min(n, len(own) - 1)] if own else ACTIONS[shot][(i + n) % len(ACTIONS[shot])].format(**words)
        d = [FRAMING[shot]]
        if empty:
            d.append(_dot(act))
        else:
            if not first:
                d.append(f"<Subject 1> continues from the same spot, both {words['hands']} in front of the chest.")
            if sing:
                d.append("<Subject 1> sings to the camera, jaw and lips following every syllable of <Audio 1>, wide on the "
                         "loud notes and small on the soft ones.")
                d.append(_pauses(m["rests"], (a + x) / FPS, (a + y) / FPS))
            if re.search(r"<Subject 1>", act):
                d.append(_dot(act))
            else:
                d.append(("While singing, " if sing else "") + "<Subject 1> " + _dot(act))
        d += [look, CAMERA[i % len(CAMERA)]]
        if not last and not empty:
            d.append(f"The movement ends with both {words['hands']} back in front of the chest.")
        verb = "sings <Audio 1>" if sing else "dances to <Audio 1>"
        text = ["subject_definitions:"] + ([] if empty else [who]) + [where, "", "summary:"]
        text.append("[reference generation] " + (f"<Scene 1> with moving light, in time with <Audio 1>." if empty else
                    f"<Subject 1> {verb} in <Scene 1>" + ("." if first else ", continuing the same performance.")) + " No subtitles.")
        text += ["", "retention_analysis:"]
        if not empty:
            text.append("<Subject 1> (throughout [Shot 1]): " + ("fully_preserved from <Picture 1>" if pics else "fully_preserved")
                        + "; one single performer in frame.")
        text.append("<Scene 1> (throughout [Shot 1]): " + (f"fully_preserved from <Picture {k}>." if len(pics) > 1 else "consistent throughout."))
        text.append("<Audio 1>: fully_copy" + (", the lead vocal sung by <Subject 1>." if sing else "."))
        text += ["", "detailed_description:", "[Shot 1] " + " ".join(x for x in d if x), "", "overall_soundscape:",
                 "The singing voice of <Audio 1>, coming from <Subject 1>." if sing else "The music of <Audio 1>.",
                 "", "non_diegetic_music:", "N/A"]
        beats.append("\n".join(text))
    return "\n||\n".join(beats)


# ---------------------------------------------------------------- rendering and joining
def cut_audio(src: str, start: int, frames: int, dst: Path, s) -> str:
    """The part of the song that drives one clip, a moment longer than the clip (silence after the end of the song)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    a = start / FPS
    r = _run([ffmpeg(s), "-y", "-v", "error", "-i", src, "-vn", "-af",
              f"atrim=start={a:.5f},asetpts=PTS-STARTPTS,apad", "-t", f"{frames / FPS + 0.1:.4f}", "-ac", "2", "-ar", "44100",
              "-c:a", "pcm_s16le", str(dst)], timeout=300)
    if r.returncode or not dst.is_file():
        raise core.JobError("err_mv_audio")
    return str(dst)


def job_values(m: dict, i: int, v: dict, folder: Path, s) -> dict:
    """Values of the multi-ref form for one segment."""
    a, b = span(m, i)
    frames, empty = grid(b - a), m["segs"][i]["shot"] == "scene"
    pics = list(v.get("pics") or [])
    if empty and len(pics) < 2:
        raise core.JobError("err_mv_scene")
    if not empty and not pics and not v.get("refmods"):
        raise core.JobError("err_mv_singer")
    wav = cut_audio(v.get("voice") or v["song"], a, frames, folder / f"seg{i + 1:02d}_{a}_{frames}.wav", s)
    out = {**core.default_values("ref"), **{k: v[k] for k in core.default_values("ref") if k in v}}
    out.update(prompt=prompt(m, i, v), audio_file=wav, audio="forced", video="", seconds=frames / FPS,
               pics=pics[1:] if empty else pics, refmods=[] if empty else list(v.get("refmods") or []))
    return out


def join(m: dict, song: str, dst: Path, s, black: bool = False) -> None:
    """All clips, each cut to its exact frames, under the untouched full song."""
    parts = []
    for i, g in enumerate(m["segs"]):
        a, b = span(m, i)
        parts.append((g["out"] if ready(m, i) else "", b - a))
    clips = [p for p, _ in parts if p]
    if not clips or (len(clips) < len(parts) and not black):
        raise core.JobError("err_mv_missing")
    sizes = [core.probe_video(p, s) for p in clips]
    w, h = max(((x["w"], x["h"]) for x in sizes), key=lambda z: z[0] * z[1])
    w, h = w // 2 * 2, h // 2 * 2
    cmd, flt, n = [ffmpeg(s), "-y", "-v", "error"], [], 0
    for k, (p, frames) in enumerate(parts):
        if p:
            cmd += ["-i", p]
            flt.append(f"[{n}:v]fps={FPS},trim=end_frame={frames},setpts=PTS-STARTPTS,scale={w}:{h}:force_original_aspect_ratio="
                       f"decrease:flags=lanczos,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p[v{k}]")
            n += 1
        else:
            flt.append(f"color=black:s={w}x{h}:r={FPS},trim=end_frame={frames},setpts=PTS-STARTPTS,setsar=1,format=yuv420p[v{k}]")
    flt.append("".join(f"[v{k}]" for k in range(len(parts))) + f"concat=n={len(parts)}:v=1:a=0[v]")
    cmd += ["-i", song, "-filter_complex", ";".join(flt), "-map", "[v]", "-map", f"{n}:a:0", "-c:v", "libx264", "-preset", "medium",
            "-crf", str(int(s.get("crf") or 16)), "-c:a", "aac", "-b:a", "320k", "-t", f"{m['total'] / FPS:.4f}",
            "-movflags", "+faststart", str(dst)]
    dst.parent.mkdir(parents=True, exist_ok=True)
    r = _run(cmd)
    if r.returncode or not dst.is_file():
        raise RuntimeError((r.stderr or b"").decode("utf-8", "replace")[-600:] or "ffmpeg")
