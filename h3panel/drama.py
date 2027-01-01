# -*- coding: utf-8 -*-
"""Short drama: one clip per line of a script, driven by the recorded voice of that line, then one film.

Lines   CSV  label, tone, text            001_章節, 平靜的說, 第1214章…
Shots   CSV  label, picture prompt, characters separated by |   (optional)
Files        <pictures>/<label>.png, <voices>/<label>.flac, <characters>/<name>.png

Lines of one place can also run as one windowed clip, see drama_chain.py.

A line of a character:  <Picture 1> character + <Picture 2> empty set, lip-synced; an inner voice keeps the lips closed.
Narrator, system, title: the picture is the first frame, the characters named in the shot are references, the voice is off-screen.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import wave
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import core, ktv, mv

FPS = core.FPS
OFF = {"旁白": "narrator", "系統提示": "system", "系统提示": "system", "系統": "system", "系统": "system", "章節": "title", "章节": "title"}
INNER = re.compile(r"獨白|独白|心聲|心声|內心|内心|心想")
LABEL = re.compile(r"^\s*(\d+)[_\-](.+?)\s*$")
# tone of the script → how it is acted; the first word found counts
TONES = [
    ("冷笑", "a cold, mocking sneer"), ("淡笑", "a faint, relaxed smile"), ("微笑", "a gentle smile"), ("苦笑", "a bitter smile"),
    ("大笑", "hearty laughter"), ("訕|讪", "an embarrassed, apologetic smile"), ("皺眉|皱眉", "a frown and narrowed eyes"),
    ("震驚|震惊|吃驚|吃惊", "wide eyes, stunned"), ("驚喜|惊喜", "delighted surprise and shining eyes"), ("眼睛一亮", "eyes lighting up with sudden hope"),
    ("沉重", "a heavy heart and lowered brows"), ("若有所思", "a thoughtful look"), ("疑惑|不解", "a puzzled look and tilted head"),
    ("長嘯|长啸|大喊|怒吼|咆哮|大喝", "a powerful shout, chest wide open, head thrown back"), ("深吸口氣|深吸口气", "a deep breath first, then a composed tone"),
    ("自語|自语|呢喃", "a low murmur as if to oneself"), ("吟詩|吟诗", "the proud rhythm of a poem, one arm sweeping outward"), ("低聲|低声|輕聲|轻声", "a hushed voice, leaning in slightly"),
    ("冰冷|冷冷|冷漠", "an icy stare and a still face"), ("沙啞|沙哑|虛弱|虚弱", "a weak, strained face"), ("含怒|憤怒|愤怒|怒", "restrained anger and a tight jaw"),
    ("淡淡", "cool indifference"), ("哭|哽咽|悲", "tears in the eyes and trembling lips"), ("害怕|恐懼|恐惧|驚恐|惊恐", "fear in the eyes"),
    ("焦急|著急|着急|急", "urgency, leaning forward"), ("得意", "smug satisfaction"), ("溫柔|温柔", "warm, tender eyes"), ("嚴肅|严肃", "a stern, serious face"),
    ("無奈|无奈|嘆|叹", "a resigned sigh"), ("激動|激动|興奮|兴奋", "excited energy"), ("笑", "a smile"), ("平靜|平静", "a calm, composed face"),
]
SPEAK = ["Medium close-up at eye level, the face and shoulders of <Subject 1> large in frame, whole face clearly visible.",
         "Medium shot at eye level, <Subject 1> from the waist up, slightly off centre, whole face clearly visible.",
         "Medium close-up from a slight side angle, <Subject 1> in three-quarter view, eyes and mouth clearly visible."]
CAMERA = ["The camera pushes in slowly and slightly.", "The camera holds steady with a slight handheld breathing motion.", "The camera drifts slowly to one side."]


# ---------------------------------------------------------------- reading
def rows_of(path: str) -> list[list[str]]:
    if not path or not Path(path).is_file():
        return []
    return [[c.strip() for c in r] for r in csv.reader(io.StringIO(mv.lyric_text(path))) if r and LABEL.match(r[0])]


def files_in(folder: str, kind: str) -> dict[str, str]:
    d = Path(folder) if folder else None
    if not d or not d.is_dir():
        return {}
    return {p.stem.strip(): str(p) for p in sorted(d.iterdir()) if p.suffix.lower() in core.EXT[kind]}


def clean(prompt: str) -> str:
    for a, b in (("，", ", "), ("。", ". "), ("、", ", "), ("：", ": "), ("！", "! "), ("（", " ("), ("）", ") ")):
        prompt = prompt.replace(a, b)
    return " ".join(prompt.split())


def shots_of(prompts: list[str]) -> list[tuple[str, str]]:
    """(What happens, the place) in every shot: picture instructions, negative clauses and the description of the place, which several
    prompts share word for word at their end, are left out; the pictures show the place."""
    split, bare = [], set()
    for p in prompts:
        p = re.sub(r"(?<!\w)'[^']*'(?!\w)", lambda m: m[0].replace("，", "\0").replace("。", "\1"), p)       # commas inside a quoted title
        plate = "background plate" in p.lower()
        keep = [s for s in re.split(r"(?<=[.!?])\s+", clean(p)) if s and not re.match(
            r"(?i)keep the face|same character|no one is speaking|action only|(<picture \d+>(,| and)*\s*)+present in", s)]
        parts = [c.strip(" .") for c in ", ".join(k.rstrip(".") for k in keep).split(", ")]
        split.append(tuple(c for c in parts if c and not re.match(r"(?i)(no|without)\b|empty scene|background plate", c)))
        if plate:
            bare.add(split[-1])                                # nothing but the place: tells where the action ends in the others
    seen: Counter = Counter()
    for t in set(split):
        for k in range(len(t)):
            seen[t[k:]] += 1
    out = []
    for t in split:
        cut = next((k for k in range(len(t)) if t[k:] in bare), None)
        if cut is None:
            cut = next((k for k in range(len(t)) if seen[t[k:]] > 1), len(t))
        out.append(tuple(", ".join(z).replace("\0", "，").replace("\1", "。") for z in (t[:cut], t[cut:])))
    return out


def is_plate(prompt: str) -> bool:
    return "background plate" in prompt.lower()


# under a narrator nobody opens the mouth: talk in the picture prompt becomes a look or a gesture
MUTE = [(r"\bto speak in an? [\w ,]*?voice ", ""), (r"\bspeaking\b", "looking"), (r"\bto speak\b", "to look"), (r"\bwhispering\b", "leaning"), (r"\bshouting\b", "agitated"),
        (r" while (reciting|chanting|singing) [\w ]*?(?= (beneath|under|in|on|at|before)\b|$)", ""), (r"\bto unleash an? [\w ]*?(roar|shout|cry)", "with blazing eyes"),
        (r"\b(talking|chatting|arguing)\b", "gesturing"), (r" without hesitation\b", " at once")]


def mute(act: str) -> str:
    for a, b in MUTE:
        act = re.sub(a, b, act)
    return act


def scan(v: dict, s) -> dict:
    """{"lines": [...], "cast": {name: picture}} from the files of the form."""
    said, shots = rows_of(v.get("lines")), {r[0]: r for r in rows_of(v.get("shots"))}
    pics, voices, people = files_in(v.get("shot_dir"), "image"), files_in(v.get("wave_dir"), "audio"), files_in(v.get("cast_dir"), "image")
    if not said:                                               # without a script: the voices are the list
        said = [[k, "", ""] for k in sorted(voices, key=lambda k: (int(LABEL.match(k)[1]) if LABEL.match(k) else 0, k)) if LABEL.match(k)]
    acts = dict(zip(shots, shots_of([(r + [""])[1] for r in shots.values()])))
    lines = []
    for r in said:
        label, tone, text = (r + ["", ""])[:3]
        name = LABEL.match(label)[2]
        kind = OFF.get(name) or ("inner" if INNER.search(tone) else "speak")
        shot = (shots.get(label) or []) + [""] * 3
        lines.append({"label": label, "name": name, "kind": kind, "tone": tone, "text": text, "act": acts.get(label, ("", ""))[0], "place": acts.get(label, ("", ""))[1], "plate": is_plate(shot[1]) if label in shots else kind in ("speak", "inner"),
                      "roles": [x.strip() for x in shot[2].split("|") if x.strip()], "pic": pics.get(label, ""), "voice": voices.get(label, "")})
    share(lines)
    names = {x["name"] for x in lines if x["kind"] in ("speak", "inner")} | {q for x in lines if x["kind"] == "narrator" for q in x["roles"]}
    for x in lines:                                            # the characters a line shows; every one needs its <name>.png
        x["need"] = [x["name"]] if x["kind"] in ("speak", "inner") else \
            [q for q in dict.fromkeys([*x["roles"], *(q for q in sorted(names) if q in x["act"])])] if x["kind"] == "narrator" else []
    cast = {n: people.get(n, "") for n in sorted(names)}
    with ThreadPoolExecutor(8) as pool:
        for x, sec in zip(lines, pool.map(lambda x: seconds(x["voice"], s), lines)):
            x["sec"] = sec
    return {"lines": lines, "cast": cast}


def share(lines: list[dict]) -> None:
    """x["set"]: the picture of the empty place, one for all lines that name the same place. With no shots CSV a line uses its
    own background, a narrator the one before."""
    first: dict[str, str] = {}
    for x in lines:
        if x["plate"] and x["pic"]:
            first.setdefault(x["place"], x["pic"])
    last = next((x["pic"] for x in lines if x["plate"] and x["pic"]), "")
    for x in lines:
        if x["place"]:
            x["set"] = first.get(x["place"], "")
        else:
            x["set"] = last = (x["pic"] if x["plate"] else "") or last


def seconds(path: str, s) -> float:
    return round(core.probe_video(path, s)["duration"], 3) if path else 0.0


def lacks(x: dict, cast: dict) -> str:
    """What keeps a line from being rendered: "voice", "cast" or ""."""
    if not x["voice"] or x["sec"] <= 0:
        return "voice"
    return "cast" if absent([x], cast) else ""


def absent(lines: list[dict], cast: dict) -> list[str]:
    """Names of the characters in these lines that have no picture, the most frequent first."""
    return [q for q, _ in Counter(q for x in lines for q in x["need"] if not cast.get(q)).most_common()]


# ---------------------------------------------------------------- prompts
def tone_of(tone: str) -> str:
    return next((en for zh, en in TONES if re.search(zh, tone)), "an expression that fits the voice")


def build(x: dict, n: int, cast: dict, style: str = "") -> tuple[str, list[str], str]:
    """(prompt, reference pictures, first frame) of line n."""
    voice = {"speak": "the voice of <Subject 1>", "inner": "the inner voice of <Subject 1>, heard as a voice-over",
             "narrator": "the voice of a narrator outside the picture", "system": "a system voice outside the picture",
             "title": "the voice of a narrator outside the picture"}[x["kind"]]
    end = (mv._dot(style) + " " if style else "") + ("" if x["kind"] == "system" else CAMERA[n % len(CAMERA)])
    if x["kind"] in ("speak", "inner"):
        pics = [cast[x["name"]]] + ([x["pic"] or x.get("set")] if x["pic"] or x.get("set") else [])
        subjects = ["The character in <Picture 1>, follow the reference picture exactly."]
        if len(pics) > 1:
            subjects.append("The location in <Picture 2>, follow the reference picture exactly.")
        where = " in <Subject 2>" if len(pics) > 1 else ""
        if x["kind"] == "speak":
            what = f"<Subject 1> speaks <Audio 1>{where}."
            act = (f"<Subject 1> speaks with {tone_of(x['tone'])}, jaw and lips following every syllable of <Audio 1>, a natural blink and a "
                   "small movement of head and hand on the stressed words. When the voice ends, <Subject 1> closes the mouth and holds the look.")
        else:
            what = f"<Subject 1> thinks in silence{where} while the inner voice of <Audio 1> is heard."
            act = ("<Subject 1> is deep in thought, lips resting closed the whole time, while the inner voice of <Audio 1> is heard. The eyes shift with "
                   "the thoughts, the brows and the breath answer to them.")
        task, shot, first = "reference generation", SPEAK[n % len(SPEAK)] + " " + act, ""
        keep = [f"<Subject {k}> (throughout [Shot 1]): fully_preserved from <Picture {k}>" + ("; one single character in frame." if k == 1 else ".")
                for k in range(1, len(subjects) + 1)]
    else:
        act, first = "" if x["kind"] == "title" else mute(x["act"]), x["pic"]      # a title is in the picture already; its words would be drawn again
        named = [x["roles"][int(k) - 1] for k in re.findall(r"(?i)<picture (\d+)>", act) if int(k) <= len(x["roles"])]
        named += [q for q in cast if q in act]                 # written out in the prompt because the picture list was full
        who = [q for q in dict.fromkeys(named) if cast.get(q)]
        pics = [cast[q] for q in who]
        tag = lambda q: f"<Subject {who.index(q) + 1}>" if q in who else "the character"  # noqa: E731
        act = re.sub(r"(?i)<picture (\d+)>", lambda m: tag(x["roles"][int(m[1]) - 1]) if int(m[1]) <= len(x["roles"]) else "the character", act)
        for q in sorted(cast, key=len, reverse=True):
            act = act.replace(q, tag(q))
        act = mv._dot(act[:1].upper() + act[1:]) if act else ""
        subjects = [f"The character in <Picture {k}>, follow the reference picture exactly." for k in range(1, len(who) + 1)]
        keep = [f"<Subject {k}> (throughout [Shot 1]): fully_preserved from <Picture {k}>; one of each in frame." for k in range(1, len(who) + 1)]
        task = "keyframe completion" + (" + reference generation" if who else "")
        what = "The video opens on the given first frame and brings it to life while " + voice.replace("outside the picture", "speaks <Audio 1>") + "."
        shot = "The shot starts exactly on the first frame and goes on from it. " + act
        if x["kind"] == "narrator":
            shot += (" " + (" and ".join(f"<Subject {k}>" for k in range(1, len(who) + 1)) + " act" + ("s" if len(who) == 1 else "") + " in silence, lips resting closed" if who
                            else "Everyone in the picture acts in silence, lips resting closed") + ", while the narrator of <Audio 1> is heard from outside the picture.")
        elif x["kind"] == "system":
            shot += (" The camera moves in at once, straight from the front, until the glowing panel is centered and spans almost the whole width of the frame, then holds "
                     "this framing while the panel pulses softly and light particles drift along its edges.")
        else:
            shot += " Clouds, mist and light move gently, everything else stays as in the first frame."
    text = ["subject_definitions:"] + [f"<Subject {k}>: {z}" for k, z in enumerate(subjects, 1)]
    if not subjects:
        text.append("The people, things and place of the first frame, exactly as they are there.")
    text += [f"<Audio 1>: {voice[0].upper()}{voice[1:]}.", "", "summary:", f"[{task} + audio reuse] {what} No subtitles.", "", "retention_analysis:", *keep,
             "<Audio 1>: fully_copy.", "", "detailed_description:", "[Shot 1] " + " ".join((shot + " " + end).split()), "",
             "overall_soundscape:", f"The recorded voice of <Audio 1>, clear and close, {voice}.", "", "non_diegetic_music:", "N/A"]
    return "\n".join(text), pics, first


# ---------------------------------------------------------------- rendering
def frames(x: dict, v: dict) -> int:
    num = lambda k, d: float(v[k]) if v.get(k) not in ("", None) else d  # noqa: E731
    return core.frames_for(max(num("min_sec", 2.0), x["sec"] + max(0.0, num("tail", 0.3))))


def ratio_of(v: dict, lines: list, s) -> str:
    """One format for the whole film: "auto" takes that of the first picture."""
    if v.get("ratio") != "auto":
        return v["ratio"]
    first = next((x["pic"] or x.get("set") for x in lines if x["pic"] or x.get("set")), "")
    if not first:
        return "16:9"
    info = core.probe_video(first, s)
    if not info["w"]:
        return "16:9"
    return min((r for r in core.VIDEO_RATIOS if r != "auto"), key=lambda r: abs(core.ratio_value(r) - info["w"] / info["h"]))


def out_dir(v: dict) -> Path:
    base = v.get("wave_dir") or v.get("shot_dir")
    return Path(base).parent / "video"


def in_words(x: dict) -> bool:
    """No first frame for a narrator, no background for a speaker: the place comes from the words of the shots CSV."""
    return not x["pic"] and not (x["kind"] in ("speak", "inner") and x["set"])


def spans(path: str) -> dict[str, list[int]]:
    """{label: [first frame, frames]} of a clip that holds several lines; its list lies next to it as .json."""
    return core.load_json(Path(path).with_suffix(".json"), None) or {}


def takes(folder: Path) -> dict[str, str]:
    """Newest finished clip of every label (003_楊凌.mp4, 003_楊凌_2.mp4 …, 001-012.mp4 with its list)."""
    out: dict[str, Path] = {}
    if folder.is_dir():
        for p in folder.glob("*.mp4"):
            m = re.match(r"^(\d+_.+?)(?:_\d+)?$", p.stem)
            for k in ([m[1]] if m else spans(str(p))):
                if p.stat().st_size and (k not in out or p.stat().st_mtime > out[k].stat().st_mtime):
                    out[k] = p
    return {k: str(p) for k, p in out.items()}


def job_values(d: dict, n: int, v: dict, prompt: str, s) -> dict:
    """Values of the multi-ref form for line n. `prompt` is the user's own text or ""."""
    x = d["lines"][n]
    miss = lacks(x, d["cast"])
    if miss:
        raise core.JobError("err_drama_" + miss)
    if in_words(x):                                            # no picture of this shot: made from characters and words
        from . import drama_chain
        return {**drama_chain.job_values(d, [n], v, {}, s, prompt), "save_as": str(out_dir(v) / f"{x['label']}.mp4")}
    text, pics, first = build(x, n, d["cast"], v.get("prompt") or "")
    count = frames(x, v)
    if count > 651 and str(v.get("window") or "off") == "off":
        raise core.JobError("err_drama_long")
    wav = mv.cut_audio(x["voice"], 0, count, core.DATA / "drama" / hashlib.sha1(str(out_dir(v)).encode("utf-8")).hexdigest()[:10] / f"{x['label'].split('_')[0]}_{count}.wav", s)
    out = {**core.default_values("ref"), **{k: v[k] for k in core.default_values("ref") if k in v}}
    out.update(prompt=prompt or text, pics=pics, first_pic=first, video="", audio_file=wav, audio="forced", seconds=count / FPS,
               ratio=ratio_of(v, d["lines"], s), save_as=str(out_dir(v) / f"{x['label']}.mp4"), drama=[x["label"]])
    return out


# ---------------------------------------------------------------- the film
def captions(text: str, start: float, length: float, widest: int = 16) -> list[tuple[float, float, str]]:
    """A long line as several short subtitles, timed by their number of characters."""
    parts = [p for p in re.findall(r"[^，。！？；、…,.!?;]+[，。！？；、…,.!?;”」』]*", text) if p.strip()] or ([text] if text.strip() else [])
    rows: list[str] = []
    for p in parts:
        if rows and len(rows[-1]) + len(p) <= widest:
            rows[-1] += p
        else:
            rows.append(p)
    total = sum(map(len, rows)) or 1
    out, t = [], start
    for r in rows:
        d = length * len(r) / total
        out.append((t, t + d, r.strip().rstrip("，。、,；;")))
        t += d
    return out


def _stamp(t: float) -> str:
    ms = max(0, round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def upscaled(clip: str, spec: str) -> Path:
    """Where the upscaled copy of a clip lies: video/up_<model>_<scale>/<same name>."""
    p = Path(clip)
    return p.parent / ("up_" + re.sub(r"[^\w.-]+", "_", spec)) / p.name


def not_upscaled(d: dict, clips: dict, spec: str) -> list[str]:
    """Clips of the film whose upscaled copy is missing or older than the clip."""
    if not spec or spec == "off":
        return []
    out = []
    for p in dict.fromkeys(clips[x["label"]] for x in d["lines"] if clips.get(x["label"])):
        u = upscaled(p, spec)
        if not u.is_file() or not u.stat().st_size or u.stat().st_mtime < Path(p).stat().st_mtime:
            out.append(p)
    return out


def odd_clips(lines: list[dict], clips: dict, s) -> tuple[str, dict[str, str], dict]:
    """(size of most frames, {clip of another size: its size}, settings that give the common size)."""
    files = Counter(clips[x["label"]] for x in lines if clips.get(x["label"]))
    with ThreadPoolExecutor(8) as pool:
        size = dict(zip(files, pool.map(lambda p: "{w}x{h}".format(**core.probe_video(p, s)), files)))
    votes = Counter()
    for p, n in files.items():
        votes[size[p]] += n
    best = votes.most_common(1)[0][0]
    odd = {p: z for p, z in size.items() if z != best}
    keys, same = ("ratio", "side", "latent_up", "latent_scale", "latent_denoise"), {}
    if odd:
        for p in files:                                        # what was set for a clip of the right size
            old = (core.load_json(Path(p).with_suffix(".meta.json"), None) or {}).get("params") or {}
            if size[p] == best and old.get("ratio") and old.get("side"):
                same = {k: old[k] for k in keys if k in old}
                break
        else:
            same = next(({"ratio": r, "side": z, "latent_up": "off"} for r in core.VIDEO_RATIOS for z in core.SIDES if core.video_size(r, int(z)) == best), {})
    return best, odd, same


def join(d: dict, v: dict, clips: dict, dst: Path, s, note=lambda k: None) -> dict:
    """All finished lines in the order of the script, cut to cut, under the original voices. → {"n", "missing", "frames"}"""
    lines = [x for x in d["lines"] if clips.get(x["label"])]
    if not lines:
        raise core.JobError("err_drama_none")
    work = core.DATA / "drama" / "join"
    work.mkdir(parents=True, exist_ok=True)
    files = list(dict.fromkeys(clips[x["label"]] for x in lines))
    spec = v.get("final_up") or "off"                          # subtitles always come last, on the upscaled picture
    seen = {p: p if spec == "off" else str(upscaled(p, spec)) for p in files}
    with ThreadPoolExecutor(8) as pool:
        info = dict(zip(files, pool.map(lambda p: (core.probe_video(seen[p], s), core.count_frames(seen[p], s), spans(p)), files)))
    sizes = Counter((i["w"], i["h"]) for i, _, _ in info.values())
    w, h = sizes.most_common(1)[0][0]
    odd = [f"{Path(p).stem} {i['w']}x{i['h']}" for p, (i, _, _) in info.items() if (i["w"], i["h"]) != (w, h)]
    if odd:                                                    # the panel asks before it comes to this, see odd_clips
        raise RuntimeError(f"{w}x{h} ≠ " + ", ".join(odd[:12]))
    rate, at, subs, pieces = 44100, 0, [], []                  # pieces: [clip, first frame, frames]
    sound = work / "voices.wav"
    with wave.open(str(sound), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(rate)
        for k, x in enumerate(lines):
            note(k)
            clip = clips[x["label"]]
            _, whole, inside = info[clip]
            start, count = inside.get(x["label"]) or (0, whole)
            count = min(count, whole - start)
            if count <= 0:
                raise RuntimeError(f"{x['label']}: {Path(clip).name}")
            piece = mv.cut_audio(x["voice"], 0, count, work / "piece.wav", s)
            need = round((at + count) * rate / FPS) - round(at * rate / FPS)          # no drift over hundreds of clips
            with wave.open(piece, "rb") as f:
                raw = f.readframes(need)
            out.writeframes(raw + b"\0" * (need * 4 - len(raw)))
            subs += [(*c, x["kind"]) for c in captions(x["text"], at / FPS, min(x["sec"], count / FPS))]
            if pieces and pieces[-1][0] == clip and sum(pieces[-1][1:]) == start:
                pieces[-1][2] += count
            else:
                pieces.append([clip, start, count])
            at += count
    items, cut = [], False
    for k, (clip, start, count) in enumerate(pieces):
        # picture only: the encoder delay of a sound track would push the picture back by a frame at every cut
        how = ["-c", "copy"]
        if (start, count) != (0, info[clip][1]):
            how, cut = ["-vf", f"trim=start_frame={start}:end_frame={start + count},setpts=PTS-STARTPTS", "-c:v", "libx264", "-crf", "10", "-pix_fmt", "yuv420p"], True
        _ff([mv.ffmpeg(s), "-y", "-v", "error", "-i", str(Path(seen[clip]).resolve()), "-map", "0:v:0", "-an", *how, str(work / f"{k}.mp4")], None, Path(clip).name)
        items.append(f"file '{k}.mp4'\nduration {count / FPS:.6f}")
    (work / "clips.txt").write_text("ffconcat version 1.0\n" + "\n".join(items) + "\n", encoding="utf-8")
    dst.parent.mkdir(parents=True, exist_ok=True)
    mode, picture = v.get("drama_subs") or "burn", ["-c:v", "copy"]
    encode = ["-c:v", "libx264", "-crf", "16", "-preset", "medium", "-pix_fmt", "yuv420p"]
    if mode == "burn" and subs:
        text = ktv.ass([(a, b, [(t, b - a)], "") for a, b, t, _ in subs], w, h, False)
        rows = text.split("Dialogue: ")
        size = int(re.search(r"(?m)^Style: [^,]*,[^,]*,(\d+)", text)[1])
        for i, (*_, words, kind) in enumerate(subs, 1):               # chapter and system texts stand in the middle of the picture
            if kind in ("title", "system"):
                head, body = rows[i].split(",,0,0,0,,", 1)
                half = (len(words) + 1) // 2 if kind == "system" and h > w and len(words) > 8 and body.count(words) == 1 else 0
                if half:                                       # upright: two rows, readable and still inside the panel
                    body = body.replace(words, words[:half] + "\\N" + words[half:])
                fit = min(100, round(78 * w / (size * max(1, half or len(words)))))      # a system text stays inside its panel
                rows[i] = head + ",,0,0,0,,{\\an5" + ("\\fscx125\\fscy125\\1c&H8CD2EB&" if kind == "title" else f"\\fscx{fit}\\fscy{fit}\\1c&HFFDC82&") + "}" + body
        (work / "subs.ass").write_text("Dialogue: ".join(rows), encoding="utf-8")
        picture = ["-vf", "ass=subs.ass", *encode]
    elif cut:
        picture = encode                                       # pieces of two encoders cannot be copied into one stream
    music = [p for p in v.get("bgm") or [] if Path(p).is_file()]
    tune, sound_map = [], ["-map", "1:a:0"]
    if music:
        ins = [y for p in music for y in ("-i", str(Path(p).resolve()))]
        same = "".join(f"[{i}:a:0]aresample={rate},aformat=channel_layouts=stereo[m{i}];" for i in range(len(music)))
        _ff([mv.ffmpeg(s), "-y", "-v", "error", *ins, "-filter_complex", same + "".join(f"[m{i}]" for i in range(len(music))) + f"concat=n={len(music)}:v=0:a=1",
             "-c:a", "pcm_s16le", str(work / "music.wav")], None, "BGM")
        long, loud = at / FPS, max(0.0, float(v.get("bgm_vol") or 0)) / 100
        tune = ["-stream_loop", "-1", "-i", "music.wav", "-filter_complex",
                f"[1:a]asplit[v][k];[2:a]volume={loud:.3f},afade=t=in:d=1.5,afade=t=out:st={max(0.0, long - 2):.3f}:d=2[b];"
                "[b][k]sidechaincompress=threshold=0.02:ratio=5:attack=60:release=700[d];[v][d]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.97:level=0[a]"]
        sound_map = ["-map", "[a]"]
    try:
        _ff([mv.ffmpeg(s), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", "clips.txt", "-i", "voices.wav", *tune, "-map", "0:v:0", *sound_map,
             *picture, "-frames:v", str(at), "-t", f"{at / FPS:.6f}", "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", str(dst.resolve())], str(work), "")
    except RuntimeError:
        dst.unlink(missing_ok=True)
        raise
    finally:
        for p in [*work.glob("*.mp4"), work / "music.wav"]:
            p.unlink(missing_ok=True)
    if mode != "off" and subs:
        dst.with_suffix(".srt").write_text("".join(f"{i}\n{_stamp(a)} --> {_stamp(b)}\n{t}\n\n" for i, (a, b, t, _) in enumerate(subs, 1)), encoding="utf-8-sig")
    return {"n": len(lines), "missing": [x["label"] for x in d["lines"] if not clips.get(x["label"])], "frames": at, "clips": files, "form": v}


def _ff(cmd: list[str], cwd, name: str) -> None:
    r = mv._run(cmd, cwd=cwd)
    if r.returncode:
        raise RuntimeError((name + ": " if name else "") + ((r.stderr or b"").decode("utf-8", "replace")[-500:] or "ffmpeg"))
