# -*- coding: utf-8 -*-
"""Short drama, lines of one place as one windowed tela run: characters + one empty place, no picture per shot.

The voices of the lines lie one after another on one track; every line is a shot of its own. A window of tela tells the shots
it shows, with the cuts counted from its own start (--window-rope local), so two windows describe their overlap alike.
"""
from __future__ import annotations

import hashlib
import re
import wave

from . import core, drama, mv, mv_cast

FPS = core.FPS
VOICE = {"narrator": "a narrator outside the picture", "title": "a narrator outside the picture", "system": "a system voice outside the picture"}


def is_on(v: dict) -> bool:
    return (v.get("chain") or "scene") == "scene"


def window(v: dict) -> int:
    return int(v["window"]) if str(v.get("window")).isdigit() else 141


def lengths(lines: list[dict], v: dict) -> list[int]:
    num = lambda k, z: float(v[k]) if v.get(k) not in ("", None) else z  # noqa: E731
    return [round(FPS * max(num("min_sec", 2.0), x["sec"] + max(0.0, num("tail", 0.3)))) for x in lines]


def groups(d: dict, some: list[int], v: dict, picked: bool = False) -> list[list[int]]:
    """Neighbouring lines, up to chain_sec long; past half of it a change of place is a good moment for the next clip.
    Lines the user picked stay together as long as tela can address the windows (0 … 63)."""
    limit = 63 * ((window(v) - 22) // 17 * 17) + window(v)
    most, out, size = limit if picked else min(limit, max(5.0, float(v.get("chain_sec") or 60)) * FPS), [], 0
    for n in sorted(some):
        long = lengths([d["lines"][n]], v)[0]
        near = out and n == out[-1][-1] + 1 and size + long <= most
        if near and (picked or size < most / 2 or d["lines"][n]["place"] == d["lines"][n - 1]["place"]):
            out[-1].append(n)
            size += long
        else:
            out.append([n])
            size = long
    return out


def setting(place: str) -> str:
    """The words of the shots CSV as the definition of a place that has no picture."""
    text = re.sub(r"(?i)^(on|at|in|inside|within) (?=(an?|the) )", "", place.strip())
    return f"The location of the scene, one and the same in every shot: {mv._dot(text)}" if text else "The location of the scene, one and the same quiet place in every shot."


def listed(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def goes_on(d: dict, n: int) -> bool:
    """Line n belongs to the same character in the same place as the line before: one unbroken shot."""
    x, y = d["lines"][n], d["lines"][n - 1] if n else None
    return bool(y) and x["kind"] in ("speak", "inner") and y["kind"] in ("speak", "inner") and (x["name"], x["place"], x["set"]) == (y["name"], y["place"], y["set"])


def frame_of(d: dict, n: int) -> str:
    """Framing and camera of the unbroken shot line n belongs to."""
    while goes_on(d, n):
        n -= 1
    return f"{drama.SPEAK[n % len(drama.SPEAK)]} {drama.CAMERA[n % len(drama.CAMERA)]}".replace("<Subject 1>", f"【{d['lines'][n]['name']}】")


def shot(d: dict, n: int) -> str:
    """What the user can edit for line n: framing and action, characters by name in 【 】, the place as 【場景】.
    A line that goes on in the shot before has no framing of its own."""
    x = d["lines"][n]
    me, cam = f"【{x['name']}】", drama.CAMERA[n % len(drama.CAMERA)]
    if x["kind"] in ("speak", "inner"):
        frame = "" if goes_on(d, n) else frame_of(d, n)
        if x["kind"] == "speak":
            act = (f"{me} speaks with {drama.tone_of(x['tone'])}, jaw and lips following every syllable, a natural blink and a small movement of head "
                   f"and hand on the stressed words, then closes the mouth and holds the look.")
        else:
            act = (f"{me} is deep in thought, lips resting closed the whole time while the inner voice of {me} is heard; the eyes shift with the thoughts, "
                   "the brows and the breath answer to them.")
        return f"{frame} {act}".strip()
    if x["kind"] == "title":
        return "Wide establishing shot of 【場景】, clouds, mist and light moving gently. The camera glides forward slowly."
    if x["kind"] == "system":
        # close and still: FFmpeg writes the text into the middle of the picture, so the panel has to be there and wide enough
        return ("Close-up shot, straight from the front, of one wide smooth translucent panel of blue-gold light. The panel is centered, spans almost the whole width of the "
                "frame and pulses softly, light particles drift along its edges, 【場景】 is softly blurred behind it. The camera is locked off and holds this framing.")
    act = drama.mute(x["act"]) or "Medium shot of 【場景】, light and air moving gently"
    act = re.sub(r"(?i)<picture (\d+)>", lambda m: f"【{x['roles'][int(m[1]) - 1]}】" if int(m[1]) <= len(x["roles"]) else "the character", act)
    for q in sorted(d["cast"], key=len, reverse=True):
        act = re.sub(rf"(?<!【){re.escape(q)}(?!】)", f"【{q}】", act)
    who = list(dict.fromkeys(q for q in re.findall(r"【(.+?)】", act) if q != "場景"))
    all_ = listed([f"【{q}】" for q in who]) if who else ""
    end = f"The frame holds {all_}, one of each, each with their own face, hair and costume. " if len(who) > 1 else ""
    end += (all_ + (" acts" if len(who) == 1 else " act") if who else "Everyone in the picture acts") + " in silence, lips resting closed."
    return f"{mv._dot(act[:1].upper() + act[1:])} {end} {cam}"


def _clock(frames: int) -> str:
    ms = round(frames * 1000 / FPS)
    return f"{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def compose(d: dict, some: list[int], v: dict, own: dict) -> dict:
    """Prompts of all windows, pictures with the windows that see them, and where every line lies."""
    lines, cast, style = [d["lines"][n] for n in some], d["cast"], mv._dot(v.get("prompt"))
    long = lengths(lines, v)
    total = mv.grid(sum(long))
    long[-1] += total - sum(long)
    if total < sum(long):
        raise core.JobError("err_drama_long")
    start = [sum(long[:k]) for k in range(len(long))]
    wins = mv.windows(total, window(v))
    told = [own.get(x["label"]) or shot(d, n) for n, x in zip(some, lines)]
    there, pics, number = [], [], {}
    for x, text in zip(lines, told):
        who = [q for q in dict.fromkeys(re.findall(r"【(.+?)】", text)) if cast.get(q)]
        there.append(who)
        for q in who:
            if q not in number:
                pics.append(cast[q])
                number[q] = len(pics)
    for x in lines:                                            # characters first, then places; <Subject N> = <Picture N>
        if x["set"] and x["set"] not in number:
            pics.append(x["set"])
            number[x["set"]] = len(pics)
    bare = len(pics) + 1                                       # places made from words go on counting
    words = list(dict.fromkeys(x["place"] for x in lines if not x["set"]))
    place_of = [number[x["set"]] if x["set"] else bare + words.index(x["place"]) for x in lines]
    seen: dict[int, list[int]] = {}
    texts = []
    for w, (a, b) in enumerate(wins):
        inside = [k for k in range(len(lines)) if min(b, start[k] + long[k]) - max(a, start[k]) >= (10 if len(lines) > 1 else 1)]
        shots, users, voices, count = [], {}, [], 0
        for i, k in enumerate(inside, 1):
            x = lines[k]
            place = place_of[k]
            body = re.sub(r"【(.+?)】", lambda m: f"<Subject {number.get(m[1], place)}>" if m[1] == "場景" or m[1] in number else "the character", told[k].replace("【場景】", f"<Subject {place}>"))
            on = i > 1 and goes_on(d, some[k])                 # same picture, only the next sentence
            if i == 1 and goes_on(d, some[k]):
                head = frame_of(d, some[k]).replace(f"【{x['name']}】", f"<Subject {number.get(x['name'], place)}>")
                body = f"{head} {body}"
            count += not on
            at = f"At {_clock(max(0, start[k] - a))}, in the same unbroken shot:" if on else f"[Shot {count}]" + ("" if i == 1 else f" At {_clock(max(0, start[k] - a))}, cut to:")
            heard = {"speak": "", "inner": ""}.get(x["kind"], f" {VOICE.get(x['kind'], '')[:1].upper()}{VOICE.get(x['kind'], '')[1:]} is heard.")
            where = "" if on or f"<Subject {place}>" in body else f" The place is <Subject {place}>."
            shots.append(f"{at} {body}{where}{heard}")
            for q in {*(number[z] for z in there[k]), place}:
                if count not in users.setdefault(q, []):
                    users[q].append(count)
                if q < bare:
                    seen.setdefault(q, [])
                    if w not in seen[q]:
                        seen[q].append(w)
            say = {"speak": "the voice of {}", "inner": "the inner voice of {}, heard as a voice-over"}.get(x["kind"], VOICE.get(x["kind"], ""))
            voices.append(say.format(f"<Subject {number.get(x['name'], 1)}>"))
        heard = ", then ".join(z for i, z in enumerate(voices) if i == 0 or z != voices[i - 1])
        people = {number[q] for k in inside for q in there[k]}
        defs = []
        for q in sorted(users):
            what = "character" if q in people else "location"
            defs.append(f"<Subject {q}>: The {what} in <Picture {q}>, follow the reference picture exactly." if q < bare else
                        f"<Subject {q}>: {setting(words[q - bare])}")
        keep = [f"<Subject {q}> (throughout {', '.join(f'[Shot {i}]' for i in users[q])}): " + (f"fully_preserved from <Picture {q}>" if q < bare else "consistent throughout")
                + ("; one single such character in frame." if q in people else ".") for q in sorted(users)]
        whom = (listed([f"<Subject {q}>" for q in sorted(people)]) if people else "") or f"<Subject {min(users)}>"
        texts.append("\n".join([
            "subject_definitions:", *defs, f"<Audio 1>: The recorded track of this scene: {heard}.", "", "summary:",
            f"[reference generation + audio reuse] A continuous drama scene with {whom}" + (", going on from the moment before" if w else "") + ", in time with <Audio 1>. No subtitles.",
            "", "retention_analysis:", *keep, "<Audio 1>: fully_copy.", "", "detailed_description:", " ".join([" ".join(shots), style]).strip(), "",
            "overall_soundscape:", f"The recorded voices of <Audio 1>, clear and close: {heard}.", "", "non_diegetic_music:", "N/A"]))
    # pictures nobody sees (only slivers at a cut) are left out and the numbers close up
    order = sorted(seen)
    close = {q: i for i, q in enumerate([*order, *range(bare, bare + len(words))], 1)}
    texts = [re.sub(r"<(Subject|Picture) (\d+)>", lambda m: f"<{m[1]} {close.get(int(m[2]), int(m[2]))}>", z) for z in texts]
    scope = ["" if len(seen[q]) == len(wins) else mv_cast.spec_of(seen[q], 0, ",") for q in order]
    if any(scope) and len(wins) > 64:                          # tela can only address windows 0 … 63
        raise core.JobError("err_mv_64")
    return {"texts": texts, "pics": [pics[q - 1] for q in order], "scope": scope, "frames": total, "windows": wins,
            "spans": {x["label"]: [a, n] for x, a, n in zip(lines, start, long)}}


def job_values(d: dict, some: list[int], v: dict, own: dict, s, prompt: str = "") -> dict:
    """Values of the multi-ref form for these lines as one run. `prompt`: the whole text by hand (a single line)."""
    lines = [d["lines"][n] for n in some]
    for x in lines:
        miss = drama.lacks(x, d["cast"])
        if miss:
            raise core.JobError("err_drama_" + miss)
    c = compose(d, some, v, own)
    folder = core.DATA / "drama" / hashlib.sha1(str(drama.out_dir(v)).encode("utf-8")).hexdigest()[:10]
    first, last = (x["label"].split("_")[0] for x in (lines[0], lines[-1]))
    track = folder / f"{first}-{last}_{c['frames']}.wav"
    track.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(track), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(44100)
        for x in lines:
            a, n = c["spans"][x["label"]]
            need = round((a + n) * 44100 / FPS) - round(a * 44100 / FPS)
            with wave.open(mv.cut_audio(x["voice"], 0, n, folder / "part.wav", s), "rb") as f:
                raw = f.readframes(need)
            out.writeframes(raw + b"\0" * (need * 4 - len(raw)))
        out.writeframes(b"\0" * 4 * 4410)                       # a moment longer than the picture
    values = {**core.default_values("ref"), **{k: v[k] for k in core.default_values("ref") if k in v}}
    name = lines[0]["label"] if len(lines) == 1 else f"{first}-{last}"
    values.update(prompt=prompt or "\n||\n".join(c["texts"]), pics=c["pics"], pic_windows=c["scope"], video="", audio_file=str(track), audio="forced",
                  seconds=c["frames"] / FPS, window=str(window(v)), ratio=drama.ratio_of(v, d["lines"], s),
                  save_as=str(drama.out_dir(v) / f"{name}.mp4"), drama=[x["label"] for x in lines])
    if len(lines) > 1:
        values["spans"] = c["spans"]
    return values
