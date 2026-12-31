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

from . import core, mv_cast

FPS = core.FPS
HOP = 0.02                                                   # seconds per loudness value
SHOTS = ["close", "mid", "dance", "scene"]                    # close / mid sing; no distant figures, they deform; dance = no singing; scene = empty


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
            words = re.sub(r"\[(?!男|女|合)[^\]]*\]|<\d+:[\d.]+>", "", line).strip()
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
    sung = m.get("sung") or []
    for a, b in windows(grid(m["total"]), win):
        silent = sum(max(0, min(y, b / FPS) - max(x, a / FPS)) for x, y in m["rests"]) > 0.85 * (min(b, m["total"]) - a) / FPS
        words = sum(max(0, min(y, b / FPS) - max(x, a / FPS)) for x, y, *_ in sung)
        row = {"a": a, "b": b, "shot": "scene" if sung and words < 0.8 else "dance" if silent and not sung else "close" if len(m["rows"]) % 3 == 1 else "mid", "act": "", "prompt": "", "who": ""}
        shared = lambda r: min(b, r["b"]) - max(a, r["a"])  # noqa: E731
        near = max(old, key=shared, default=None)
        if near:
            told = [r for r in old if r["act"] and shared(r) >= min(b - a, r["b"] - r["a"]) / 2]
            row.update(shot=near["shot"], who=near.get("who", ""), act=max(told, key=shared)["act"] if told else "")
        elif m["rows"] and repeats([*m["rows"], row], len(m["rows"])):
            row["shot"] = m["rows"][-1]["shot"]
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
    if m["lines"]:                                             # intro, interlude and ending: where the lyrics pause
        from . import ktv
        m["sung"] = [(x, y, who) for x, y, _, who in ktv.timed(lyric, m["rests"], m["total"] / FPS)]
    lay_out(m, win)
    return m


# ---------------------------------------------------------------- prompts
WORDS = {"person": {"hand": "right hand", "hands": "hands", "paw": "hand"}, "animal": {"hand": "right front paw", "hands": "front paws", "paw": "front paw"}}
FRAMING = {
    "close": "Medium close-up at eye level, the face and upper body of <Subject 1> filling the frame, whole face clearly visible.",
    "mid": "Eye-level medium shot from the front, <Subject 1> centered, whole face clearly visible.",
    "dance": "Eye-level medium shot from the front, <Subject 1> large in frame from the hips up, whole face clearly visible.",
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
            "leans from side to side and waves the {hand} over the head"],
    "duet": ["sway side by side on the beat and turn their faces toward each other for a moment",
             "lean toward the camera together and lift one {paw} each on the strong note",
             "move the shoulders in the same rhythm and smile at each other"],
    "dance": ["dances on the spot to the rhythm, hips and shoulders swinging, both {hands} moving in front of the body",
              "bounces on the beat facing the camera and lifts both {hands} in the air",
              "moves the shoulders and hips in time with the drums, {hand} sweeping across the body"],
    "scene": ["Light sweeps slowly across the room and reflections drift over the surfaces.",
              "Thin haze moves through the light and small details glint in time with the music."],
}
CAMERA = ["The camera pushes in slowly and slightly.", "The camera holds steady with a slight handheld breathing motion.",
          "The camera moves in a small arc and keeps the same distance.", "The camera drifts slowly to one side."]
# stage light: what the set is dressed with, two quiet movements of the light (in turn) and one for the loud parts
LIGHTS = {
    "disco": (
        "dressed for a disco party: dimmed room light, a slowly rotating mirror ball, small warm string lights, soft red, green and gold spotlights",
        "Mirror-ball light dots drift over {who} and the set.",
        "The string lights glow warmly behind {who} while mirror-ball dots glide over the walls.",
        "Red, green and gold spotlights sweep across {who} on the beat and the mirror ball scatters bright sparks of light.",),
    "concert": (
        "lit like a concert stage: dimmed room light, strong colored backlight, moving spotlight beams visible in thin haze",
        "Moving spotlight beams cross behind {who} through the thin haze.",
        "A soft spotlight stays on {who} while blue and magenta beams move slowly behind.",
        "The colored backlight pulses on the beat and bright beams fan out behind {who}.",),
    "laser": (
        "lit like an electronic music show: dark room, thin haze, fine green and blue laser beams, a cool white key light on the performer",
        "Fine laser beams move slowly through the haze behind {who}.",
        "Blue light breathes in the haze around {who}, thin green lines gliding overhead.",
        "Laser beams open into a wide fan behind {who} on the beat, the haze glowing green and blue.",),
    "neon": (
        "lit for a night club: dimmed room light, glowing pink and cyan neon tubes, colored reflections on the surfaces",
        "Pink and cyan neon light slides over {who} with the rhythm.",
        "Colored neon reflections move over the surfaces around {who}.",
        "The neon tubes brighten on every beat and tint {who} in pink and cyan.",),
    "retro": (
        "lit like an eighties music video: violet and orange gradient light, a glowing round sun lamp behind the performer, glossy reflections",
        "Violet and orange light blends softly over {who}.",
        "The round lamp glows behind {who} and draws a warm rim along the outline.",
        "The violet and orange light swaps sides on the beat, the round lamp shining brightly behind {who}.",),
    "festival": (
        "dressed for a summer festival night: strings of colored paper lanterns, warm golden light, small floating confetti",
        "Paper lanterns sway gently behind {who}, their warm light moving over the set.",
        "Golden lantern light rests on {who} while a few pieces of confetti float down.",
        "Colorful confetti rains down around {who} and the lanterns glow brighter with the beat.",),
    "christmas": (
        "dressed for Christmas: dimmed room light, warm twinkling fairy lights, red and green accents, a decorated tree glowing in the background",
        "Fairy lights twinkle softly behind {who}.",
        "The tree glows in the background and golden light rests on {who}.",
        "All the fairy lights sparkle with the beat and red and green light sweeps over {who}.",),
    "starry": (
        "turned into a starry night: deep blue light, countless tiny star lights on the walls and ceiling, a soft silver key light",
        "Tiny star lights drift slowly over the walls behind {who}.",
        "Soft silver light rests on {who} while the stars twinkle in the deep blue.",
        "The star lights swirl brightly around {who} and a glittering band of light moves across the background.",),
    "aurora": (
        "lit like a night under the aurora: dark blue light, flowing green and violet curtains of light across the background",
        "Green and violet light flows slowly behind {who} like silk.",
        "The aurora light brushes softly over the face of {who}.",
        "The curtains of light grow bright and wave with the music behind {who}.",),
    "sunset": (
        "lit by a low evening sun: warm orange light from the side, long soft shadows, fine dust glowing in the air",
        "Warm orange light touches {who} from the side, dust glowing in the air.",
        "Long soft shadows move slowly over the set behind {who}.",
        "The low sun flares behind {who} and draws a bright golden rim along the outline.",),
    "moonlight": (
        "lit by moonlight through a window: cool blue light, soft shadows, thin mist, one small warm lamp in the background",
        "Cool moonlight rests on {who}, thin mist drifting behind.",
        "The small warm lamp glows behind {who} against the blue light.",
        "The moonlight grows brighter on {who} and silver light spreads through the mist.",),
    "spotlight": (
        "lit like a theater stage: dark surroundings, one white spotlight from above, a soft rim light, fine dust in the beam",
        "The white spotlight rests on {who}, dust glowing in the beam.",
        "A soft rim light traces the outline of {who} against the dark set.",
        "The spotlight brightens on {who} and a second beam opens from behind."),
    "arena": (
        "lit like a sold-out arena: dark blue light, a sea of tiny phone lights in the background, wide white beams from above",
        "A sea of tiny lights sways slowly behind {who}.",
        "Blue light rests on {who} while white beams drift overhead.",
        "White beams sweep down over {who} and the sea of lights waves with the beat."),
    "cyber": (
        "lit like a futuristic city night: teal and magenta light, glowing panels in the background, wet shiny reflections",
        "Teal and magenta light slides over {who}, the panels glowing behind.",
        "Reflections shimmer on the shiny surfaces around {who}.",
        "The glowing panels pulse with the beat and flood {who} in teal and magenta."),
    "rain": (
        "set on a rainy night: cool blue light, fine rain glowing in the backlight, warm street lamps blurred in the background",
        "Fine rain glows in the backlight behind {who}.",
        "Warm lamps shine out of focus behind {who} in the blue light.",
        "The backlight grows bright and the raindrops sparkle around {who}."),
    "snow": (
        "set in a quiet snowy night: soft blue light, large snowflakes falling slowly, small warm lamps in the background",
        "Snowflakes fall slowly around {who}.",
        "Warm lamplight touches {who} against the soft blue night.",
        "The light brightens and the snowflakes sparkle and swirl around {who}."),
    "sakura": (
        "set under cherry blossoms: soft pink light, drifting petals, warm paper lanterns glowing in the background",
        "Pink petals drift gently past {who}.",
        "Lantern light glows softly behind {who}.",
        "A swirl of petals dances around {who} while the pink light brightens."),
    "firefly": (
        "set in a summer night garden: deep green and blue light, many tiny golden fireflies, a soft warm key light",
        "Golden fireflies float slowly around {who}.",
        "Soft warm light rests on {who} in the deep green night.",
        "The fireflies rise together around {who} and glow brighter with the melody."),
    "ocean": (
        "lit like an underwater dream: turquoise light, rippling light patterns on the walls, tiny glowing bubbles",
        "Rippling turquoise light moves over {who}.",
        "Tiny glowing bubbles rise slowly behind {who}.",
        "Bright rays of light fall from above and the ripples dance over {who}."),
    "fireworks": (
        "set on a festival night with fireworks: dark blue sky light, colorful bursts out of focus in the background, a warm key light",
        "Small bursts of color bloom softly behind {who}.",
        "Warm light rests on {who} while golden sparks fade in the background.",
        "Large fireworks open behind {who} on the beat and tint the outline in gold and red."),
    "warm": (
        "lit for an intimate ballad: dimmed room light, small warm string lights, a soft golden key light, gentle glowing bokeh",
        "Soft golden light rests on {who}, warm bokeh glowing behind.",
        "The string lights shimmer slowly around {who}.",
        "The golden light grows brighter on {who} with the melody.",),
    "candle": (
        "lit by many candles: dark warm room, small golden flames in the background, soft flickering light",
        "Candlelight flickers gently over {who}.",
        "Small golden flames glow out of focus behind {who}.",
        "The candlelight brightens and golden light dances over {who} with the melody.",),
}
DUET = {
    "close": "Medium close-up at eye level, <Subject 1> on the left and <Subject 2> on the right, shoulder to shoulder, both faces clearly visible.",
    "mid": "Eye-level medium two-shot from the front, <Subject 1> on the left and <Subject 2> on the right, side by side, both faces clearly visible.",
}
SINGER = {"": "The singer", "man": "The male singer", "woman": "The female singer", "animal": "The animal singer"}
MOVE = {"close": "a medium close-up of the face and upper body", "mid": "a medium shot from the front",
        "dance": "a medium shot from the hips up"}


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


def _act(m: dict, n: int, animal: bool, two: bool = False) -> str:
    """What happens in window n: the user's words, else two of the stock moves."""
    row = m["rows"][n]
    if row["act"].strip():
        return row["act"].strip()
    if repeats(m["rows"], n) and m["rows"][n - 1]["shot"] == row["shot"]:
        return _act(m, n - 1, animal, two)
    stock = ACTIONS["duet" if two else row["shot"]]
    text = stock[n % len(stock)]
    if row["shot"] != "scene":
        text += f"; next {'they' if two else 'it' if animal else 'the singer'} {stock[(n + 1) % len(stock)]}"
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


def loud(m: dict, n: int) -> bool:
    """Window n belongs to the loudest third of the song (chorus)."""
    wave, dt, rows = m.get("wave") or [], m.get("wave_dt") or 0, m["rows"]
    if not wave or not dt or len(rows) < 3:
        return False
    if repeats(rows, n):
        return loud(m, n - 1)
    level = []
    for row in rows:
        part = wave[int(row["a"] / FPS / dt):max(int(row["a"] / FPS / dt) + 1, int(row["b"] / FPS / dt))]
        level.append(sum(part) / len(part) if part else 0.0)
    order = sorted(level)
    return level[n] >= order[-max(1, len(order) // 3)] and level[n] > 1.1 * order[len(order) // 2]


def on_screen(m: dict, v: dict) -> list[tuple[list[int], int]]:
    """Per window: the characters (indexes of mv_cast.people) and the set (index of v["sets"], -1 = none)."""
    rows = m["rows"]
    who = mv_cast.singers(rows, mv_cast.people(v), m.get("sung") or [], FPS)
    where = mv_cast.places(rows, v.get("sets") or [])
    fixed = {n for _, spec in v.get("sets") or [] for n in mv_cast.parse(spec)}
    for n in range(1, len(rows)):
        if repeats(rows, n):                                   # mostly the same moment as the window before: the same picture
            who[n] = who[n] if rows[n].get("who") else who[n - 1]
            where[n] = where[n] if n in fixed else where[n - 1]
    return list(zip(who, where))


def beat(m: dict, n: int, v: dict) -> str:
    """The six-section prompt of window n. Pictures carry the numbers of the form: characters first, then sets."""
    for x in m["rows"]:
        x["shot"] = x["shot"] if x["shot"] in SHOTS else "mid"         # saved with the former full-body shot
    rows, cast = m["rows"], mv_cast.people(v)
    row, last = rows[n], n == len(rows) - 1
    mine, shot = own_part(m, n, v), row["shot"]
    empty, sing = shot == "scene", shot in ("close", "mid")
    if "detailed_description:" in mine:
        return for_song(mine, sing)
    stage = on_screen(m, v)
    who, place = stage[n]
    two = len(who) == 2 and not empty
    kinds = [cast[i][1] for i in who] or [mv_cast.bare(v)]
    animal = all(k == "animal" for k in kinds[:1 + two])
    words = WORDS["animal" if animal else "person"]
    # the performance only goes on from the window before when the same characters are in the same place
    same = lambda k: 0 <= k < len(rows) and stage[k] == stage[n] and rows[k]["shot"] != "scene"  # noqa: E731
    S = "<Subject 1> and <Subject 2>" if two else "<Subject 1>"
    people = []
    for k, kind in enumerate(kinds[:1 + two], 1):
        line = f"<Subject {k}>: {SINGER.get(kind, 'The singer')}" + (f" in <Picture {who[k - 1] + 1}>, follow the reference picture exactly." if who else ".")
        people.append(line + (" It stands upright on its hind legs and performs like a pop singer." if kind == "animal" else ""))
    pic = len(cast) + place + 1
    where = "<Scene 1>: " + (f"The location in <Picture {pic}>, follow the reference picture exactly." if place >= 0
                             else "" if v.get("scene_note") else "A concert stage with warm backlight and thin haze.")
    dress, *beams = LIGHTS.get(v.get("light"), ("",))
    if dress and where.endswith("."):
        where = f"{where[:-1]}, {dress}."
    elif dress:                                              # only the user's own words describe the set
        where += f"A set {dress}."
    where = (where + " " + _dot(v.get("scene_note"))).replace(":  ", ": ").rstrip()
    d = [DUET["close" if shot == "close" else "mid"] if two else FRAMING[shot]]
    if not empty and not two and same(n - 1) and rows[n - 1]["shot"] != shot:
        d = [f"The camera glides smoothly into {MOVE[shot]}, the whole face of <Subject 1> clearly visible."]
    if beams:
        d.append(beams[2 if loud(m, n) else n % 2].format(who="<Scene 1>" if empty else S))
    act = _act(m, n, animal, two)
    if empty:
        d.append(_dot(act))
    else:
        if same(n - 1):
            d.append(f"{S} continue{'' if two else 's'} from the same spot, " + (words["hands"] if two else f"both {words['hands']}") + " in front of the chest.")
        if sing:
            d.append(f"{S} sing{' together' if two else 's'} to the camera, jaw{'s' if two else ''} and lips following every syllable of "
                     "<Audio 1>, wide on the loud notes and small on the soft ones.")
            rest = _pauses(m["rests"], row["a"] / FPS, row["b"] / FPS)
            if two:
                rest = rest.replace("<Subject 1> closes the mouth", "both close their mouths").replace("takes a short", "take a short") \
                    .replace("opens it wide", "open them wide").replace("holds the pose", "hold the pose").replace("the mouth stays", "the mouths stay") \
                    .replace("<Subject 1> opens the mouth", "both open their mouths").replace("<Subject 1> keeps the mouth", "both keep their mouths") \
                    .replace("and moves with", "and move with")
            d.append(rest)
        d.append(_dot(act) if "<Subject" in act else ("While singing, " if sing else "") + f"{S} " + _dot(act))
    d += [_dot(v.get("prompt")) if v.get("prompt_mode") != "custom" and not is_own(v.get("prompt") or "") else "", CAMERA[n // 2 % len(CAMERA)]]
    if not last and not empty and same(n + 1):
        d.append("The movement ends with " + (f"their {words['hands']}" if two else f"both {words['hands']}") + " back in front of the chest.")
    shots = "[Shot 1] " + " ".join(z for z in d if z)
    if mine:                                                 # only the shots were written: word for word, between our definitions
        shots = "\0"
    verb = ("sing" if sing else "dance to") if two else ("sings" if sing else "dances to")
    text = ["subject_definitions:"] + ([] if empty else people) + [where, "", "summary:"]
    text.append("[reference generation] " + ("<Scene 1> with moving light, in time with <Audio 1>." if empty else
                f"{S} {verb} <Audio 1> in <Scene 1>" + (", continuing the same performance." if same(n - 1) else ".")) + " No subtitles.")
    text += ["", "retention_analysis:"]
    if not empty:
        for k in range(1, 2 + two):
            text.append(f"<Subject {k}> (throughout [Shot 1]): fully_preserved" + (f" from <Picture {who[k - 1] + 1}>" if who else "")
                        + ("." if two else "; one single performer in frame."))
    text.append("<Scene 1> (throughout [Shot 1]): " + (f"fully_preserved from <Picture {pic}>" if place >= 0 else "consistent throughout")
                + (", with the stage lighting added." if dress else "."))
    text.append(AUDIO_KEPT[sing].replace("<Subject 1>", S))
    text += ["", "detailed_description:", shots, "", "overall_soundscape:",
             AUDIO_HEARD[sing].replace("<Subject 1>", S),
             "", "non_diegetic_music:", "N/A"]
    out = "\n".join(text)
    # character N is <Subject N> in every window; own shots that only speak of <Subject 1> keep that number
    if who and (not mine or any(f"<Subject {i + 1}>" in mine for i in who)):
        number = {k: i + 1 for k, i in enumerate(who, 1)}
        out = re.sub(r"<Subject (\d+)>", lambda q: f"<Subject {number.get(int(q[1]), int(q[1]))}>", out)
    if "<Scene" not in mine:
        # the place is a subject as well (official H3 guide) and goes on counting: <Subject N> = <Picture N> for sets too
        out = out.replace("<Scene 1>", f"<Subject {max(1, len(cast)) + max(place, 0) + 1}>")
    return out.replace("\0", mine if mine.startswith("[Shot") else "[Shot 1] " + mine)


def pictures(m: dict, first: int, last: int, v: dict) -> tuple[list[str], list[str], list[str]]:
    """(prompts of the windows, pictures, windows that see each picture) for windows first … last. A picture belongs to the
    windows whose prompt names it; the ones nobody names are left out and the numbers close up."""
    cast, sets = mv_cast.people(v), v.get("sets") or []
    files = [c[0] for c in cast] + [p for p, _ in sets]
    texts, seen = [beat(m, n, v) for n in range(first, last + 1)], {}
    stage = on_screen(m, v)
    for k, text in enumerate(texts):
        named = {int(x) for x in re.findall(r"<Picture (\d+)>", text) if 0 < int(x) <= len(files)}
        if not named:                                          # own words without a tag: what the list says
            who, place = stage[first + k]
            named = {i + 1 for i in who} | ({len(cast) + place + 1} if place >= 0 else set())
        for x in named:
            seen.setdefault(x, []).append(k)
    order = sorted(seen)
    number = {x: i for i, x in enumerate(order, 1)}
    texts = [re.sub(r"<Picture (\d+)>", lambda q: f"<Picture {number.get(int(q[1]), int(q[1]))}>", x) for x in texts]
    for k, x in enumerate(texts):                              # try-outs: <Subject N> stays <Picture N>
        if cast and not own_part(m, first + k, v):
            texts[k] = re.sub(r"<Subject (\d+)>", lambda q: f"<Subject {number.get(int(q[1]), int(q[1]))}>", x)
    scope = ["" if len(seen[x]) == len(texts) else mv_cast.spec_of(seen[x], 0, ",") for x in order]
    if any(scope) and len(texts) > 64:                         # tela can only address windows 0 … 63
        raise core.JobError("err_mv_64")
    return texts, [files[x - 1] for x in order], scope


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
    if not mv_cast.people(v) and not v.get("refmods"):
        raise core.JobError("err_mv_singer")
    texts, pics, scope = pictures(m, first, last, v)
    a, b = m["rows"][first]["a"], m["rows"][last]["b"]
    wav = cut_audio(v.get("voice") or v["song"], a, b - a, folder / f"song_{a}_{b - a}.wav", s)
    out = {**core.default_values("ref"), **{k: v[k] for k in core.default_values("ref") if k in v}}
    out.update(prompt="\n||\n".join(texts), pics=pics, pic_windows=scope, audio_file=wav, audio="forced", video="",
               seconds=(b - a) / FPS, window=m["win"])
    return out


def ready(m: dict) -> bool:
    out = (m.get("film") or {}).get("out")
    return bool(out) and Path(out).is_file()


def picture_of(film: dict) -> str:
    """The upscaled film if there is one: subtitles always come last."""
    up = film.get("up") or {}
    return up["out"] if up.get("out") and Path(up["out"]).is_file() else film["out"]


def needs_finish(v: dict) -> bool:
    """tela already puts the song under the picture. Another file is only made for lyrics on the picture, or when the
    singer was driven by a separate vocal track and the full song has to come back."""
    there = lambda k: bool(v.get(k)) and Path(v[k]).is_file()  # noqa: E731
    return there("voice") or (there("lyric") and v.get("subs") != "off")


def finish(m: dict, v: dict, dst: Path, s) -> None:
    """The finished video with the full song and, if there are lyrics, the subtitles. The video of tela stays as it is."""
    from . import ktv
    dst.parent.mkdir(parents=True, exist_ok=True)
    film, song = str(Path(picture_of(m["film"])).resolve()), str(Path(v["song"]).resolve())
    off = float(m["film"].get("from") or 0) / FPS              # a try-out begins inside the song
    subs, picture, work, sub = v.get("subs") or "ktv", ["-c:v", "copy"], dst.parent, None
    if subs != "off" and v.get("lyric") and Path(v["lyric"]).is_file():
        info = core.probe_video(film, s)
        lines = ktv.timed(v["lyric"], m["rests"], m["total"] / FPS)
        if not lines:
            raise core.JobError("err_mv_lyric")
        work = core.DATA / "mv"
        work.mkdir(parents=True, exist_ok=True)
        sub = work / f"lyrics_{uuid.uuid4().hex[:8]}.ass"        # a plain name: no escaping inside the filter
        sub.write_text(ktv.ass(lines, info["w"], info["h"], subs == "ktv", inks=mv_cast.inks(v)), encoding="utf-8")
        picture = ["-vf", f"setpts=PTS+{off:.5f}/TB,ass={sub.name},setpts=PTS-{off:.5f}/TB" if off else f"ass={sub.name}", "-c:v", "libx264", "-crf", "14", "-preset", "medium", "-pix_fmt", "yuv420p"]
    part = ["-af", f"atrim=start={off:.5f},asetpts=PTS-STARTPTS", "-t", f"{core.count_frames(film, s) / FPS:.5f}"] if "from" in m["film"] else []
    r = _run([ffmpeg(s), "-y", "-v", "error", "-i", film, "-i", song, "-map", "0:v:0", "-map", "1:a:0", *picture, *part,
              "-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart", str(dst.resolve())], cwd=str(work))
    if sub:
        sub.unlink(missing_ok=True)
    if r.returncode or not dst.is_file():
        dst.unlink(missing_ok=True)
        raise RuntimeError((r.stderr or b"").decode("utf-8", "replace")[-600:] or "ffmpeg")
