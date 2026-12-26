# -*- coding: utf-8 -*-
"""MiniMax-H3 official prompt-writing guides (references/base-en.txt, ref-en.txt) as an LLM system prompt,
with the exact number of `||` window beats H3 Panel will render, plus output validation and one repair pass.
Independent implementation (same route / alignment-line rules as the official guide)."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent / "skills" / "h3-prompt-writing"
BASE_SECTIONS = ("integrated_multimodal_description", "overall_soundscape", "non_diegetic_music")
REF_SECTIONS = ("subject_definitions", "summary", "retention_analysis", "detailed_description",
                "overall_soundscape", "non_diegetic_music")


@dataclass(frozen=True)
class Route:
    kind: str            # T2VA | I2VA | FL2VA | L2VA | Ref2VA
    guide: str
    sections: tuple[str, ...]


def route_for(mode: str, values: dict[str, Any]) -> Route:
    if mode == "ref":
        return Route("Ref2VA", "references/ref-en.txt", REF_SECTIONS)
    first, last = bool(values.get("first")), bool(values.get("last"))
    kind = "FL2VA" if first and last else "I2VA" if first else "L2VA" if last else "T2VA"
    if kind != "T2VA":
        return Route(kind, "", ())                    # keyframes: tela's compact prompt, see keyframe_system_prompt
    return Route(kind, "references/base-en.txt", BASE_SECTIONS)


def plan_windows(values: dict[str, Any]) -> tuple[int, int, float, float]:
    """(total frames, beats, effective seconds of the whole clip, seconds per window)."""
    from . import core
    frames = core.frames_for(float(values.get("seconds") or 5))
    win = str(values.get("window") or "off")
    if win in ("True", "true", "1"):
        win = "141"
    beats, wsec = 1, frames / 24
    if win.isdigit() and frames > int(win):
        w, o = int(win), 22
        beats = 1 + math.ceil((frames - w) / (w - o))
        wsec = w / 24
    return frames, beats, frames / 24, wsec


KEYFRAME_KINDS = ("I2VA", "FL2VA", "L2VA")
_KEYFRAME_TASK = {
    "I2VA": "The attached image is the exact FIRST frame of the video. Describe how the action and the camera move on from it.",
    "FL2VA": "The first attached image is the exact FIRST frame and the second is the exact LAST frame. Describe the camera "
             "trajectory and how the subjects travel from the opening frame to the closing frame in one continuous path.",
    "L2VA": "The attached image is the exact LAST frame of the video. Infer a plausible earlier state and describe how the "
            "action and the camera arrive at it.",
}


def keyframe_system_prompt(route: Route, eff: float) -> str:
    """tela 0.6.1 skills/tela (models/minimax-h3.md section 7, tasks/minimax-h3/i2v.md): --first-frame / --last-frame
    are unlabeled keyframes, so a short plain prompt without <Picture N>, alignment line or section headers."""
    return (f"You write prompts for MiniMax-H3 keyframe video ({route.kind}, {eff:.2f} s, single pass). "
            f"{_KEYFRAME_TASK[route.kind]}\n\n=== RULES ===\n"
            "- One paragraph of 1 to 3 concrete English sentences (about 30 to 90 words, dialogue not counted).\n"
            "- Cover: one camera move with direction and speed, the subject's causal chain of motion, physical continuity "
            "(wind, rain, cloth, hair), and the ambient sound at the end.\n"
            "- The images already fix the look: do not re-describe faces or clothing in detail; name subjects simply "
            "('the woman', 'the boat').\n"
            "- The images are unlabeled keyframes. Never write <Picture 1>, 'Picture 1', 'the first image', 'reference image' "
            "or a sentence about how images align with the video.\n"
            "- No section headers, no [Shot N], no timestamps, no '||', no resolution or aspect ratio.\n"
            "- Positive wording only. When the user asks for no music, write 'ambient sound only'. Mention music only when asked.\n"
            "- Dialogue only when the user's notes contain speech. Then write it as: (S1) says: <d>[Chinese] verbatim line</d> "
            "(or [English] ...), in the user's language, untranslated, 2 to 3 words per second at most.\n"
            "Output only the prompt text: no markdown, no commentary.")


def _validate_keyframe(t: str) -> list[str]:
    errs = []
    if "```" in t:
        errs.append("contains markdown code fences")
    if re.search(r"(?i)<?\bpicture\s*\d|\b(first|second|last|reference) image\b", t):
        errs.append("mentions the images (<Picture N> / 'the first image'); keyframes are unlabeled")
    if "||" in t:
        errs.append("contains '||'")
    if re.search(r"(?im)^\s*(" + "|".join(sorted({*BASE_SECTIONS, *REF_SECTIONS})) + r")\s*:", t) or re.search(r"\[Shot\s*\d", t):
        errs.append("uses section headers or [Shot N]")
    if len(re.sub(r"(?s)<d>.*?</d>", "", t).split()) > 130:
        errs.append("is longer than 3 sentences / 90 words")
    return errs


TASKS = {   # per-route task wording (Tela-H3-Studio comfy_llm.run_polish_prompt / run_ai_write_prompt)
    "Ref2VA": "Rewrite the user's multi-reference video draft into a complete MiniMax-H3 Ref2VA 6-section prompt. "
              "Keep all <Picture N>, <Video N>, <Audio N> and <Subject N> tags consistent.",
    "T2VA": "Rewrite the user's draft into a complete MiniMax-H3 T2VA prompt with concrete camera moves, continuous "
            "physical actions and synchronized sound.",
}


def runtime_rules(route: Route, eff: float) -> str:
    """Official pacing / shot / dialogue / sound rules (Studio _build_h3_video_prompt_rules)."""
    body = "detailed_description" if route.kind == "Ref2VA" else "integrated_multimodal_description"
    return (
        "Pace camera motion, physical actions and dialogue naturally for this exact duration without repeating scenes. "
        f"Start {body} with '[Shot 1]' stating the visual style and the opening framing (no timestamp on Shot 1). "
        "If a scene cut happens, write '[Shot 2] At 00:xx.xxx, the camera cuts to ...' with strictly increasing timestamps. "
        "Dialogue: ONLY write spoken lines when the user's notes mention speech, dialogue, talking or give lines; never "
        "invent dialogue for silent shots. When there is dialogue, use stable speaker IDs and exactly this format: "
        "(S1) says: <d>[Chinese] verbatim line</d> (or <d>[English] ...</d>). Keep each line short (6-16 Chinese "
        "characters or 3-8 English words), one speaker per shot, never let a line cross a shot cut or a '||' window "
        "boundary, keep the language of the user's line, never translate it, never add a translation in brackets and "
        "never repeat it. overall_soundscape: 1-3 concise English sentences of ambient sound and physical foley only "
        "(no dialogue). non_diegetic_music: write 'N/A' unless the user explicitly asks for background music / BGM / score. "
        "Use positive wording (describe what is there, not what is absent).")


def system_prompt(mode: str, values: dict[str, Any]) -> tuple[str, Route, int, float]:
    route = route_for(mode, values)
    if route.kind in KEYFRAME_KINDS:
        eff = plan_windows(values)[2]
        return keyframe_system_prompt(route, eff), route, 1, eff
    guide = (SKILL_DIR / route.guide).read_text(encoding="utf-8").strip()
    frames, beats, eff, wsec = plan_windows(values)
    heads = "\n".join(f"{h}:" for h in route.sections)
    if beats >= 2:
        timing = (f"The video is {eff:.2f} s ({frames} frames) rendered as {beats} overlapping context windows of about "
                  f"{wsec:.2f} s each. Write EXACTLY {beats} complete prompt blocks separated by a line containing only "
                  "'||'. Block k describes ONLY the k-th consecutive beat of the story (what happens during that window), "
                  "continuing seamlessly from the previous block with the same characters, wardrobe, location, lighting "
                  "and speaker IDs. Every block repeats ALL the section headers below. Timestamps restart inside each "
                  f"block: [Shot 1] has no time, later shots use At MM:SS.mmm relative to that block (< {wsec:.2f} s). "
                  "Do not repeat the same action or dialogue in two blocks.")
    else:
        timing = (f"The video is {eff:.2f} s ({frames} frames), one single pass. Output ONE block and never write '||'. "
                  f"Cut times must stay below {eff:.2f} s.")
    first = "Do not write any image-alignment line; start directly with the first section header.\n"
    sys = (f"=== OFFICIAL MiniMax-H3 PROMPT GUIDE ({route.guide}) ===\n{guide}\n\n"
           f"=== TASK ===\n{TASKS.get(route.kind, '')} Follow the guide. "
           + ("<Video 1> is an attached motion reference video (not shown); keep its tag. " if values.get("video") else "")
           + "Write everything in English; keep dialogue / lyrics inside <d>[Language] ...</d> and visible on-screen text "
           "in their original language. Reference images, when attached, are shown in order as Picture 1, 2, ...\n\n"
           f"=== TIMING ===\n{timing}\n\n=== RULES ===\n{runtime_rules(route, eff)}\n\n"
           f"=== OUTPUT FORMAT ===\n{first}Use these exact lowercase section headers in this order:\n{heads}\n"
           "Output only the plain-text prompt: no markdown fences, no commentary.")
    return sys, route, beats, eff


def validate(text: str, route: Route, beats: int, eff: float) -> list[str]:
    errs: list[str] = []
    t = re.sub(r"(?s)<think>.*?</think>", "", text or "").strip()
    if not t:
        return ["empty output"]
    if route.kind in KEYFRAME_KINDS:
        return _validate_keyframe(t)
    if "```" in t:
        errs.append("contains markdown code fences")
    parts = [p.strip() for p in t.split("||")]
    if len(parts) != beats:
        errs.append(f"expected {beats} '||' blocks, got {len(parts)}")
    for i, b in enumerate(parts):
        pos = []
        for h in route.sections:
            m = list(re.finditer(rf"(?m)^[ \t]*{re.escape(h)}:", b))
            if not m:
                errs.append(f"block {i + 1} is missing '{h}:'")
            else:
                pos.append(m[0].start())
        if len(pos) == len(route.sections) and pos != sorted(pos):
            errs.append(f"block {i + 1} has the section headers out of order")
    return errs


def clean(text: str) -> str:
    t = re.sub(r"(?s)<think>.*?</think>", "", text or "").strip()
    t = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", t).strip()
    return "\n||\n".join(p.strip() for p in t.split("||"))


def repair_note(errs: list[str], route: Route, beats: int, eff: float) -> str:
    head = "Your previous prompt failed validation:\n" + "\n".join(f"- {e}" for e in errs)
    if route.kind in KEYFRAME_KINDS:
        return head + "\n\nRewrite the COMPLETE prompt as one paragraph of 1 to 3 sentences, following every rule. Plain text only."
    return (head + f"\n\nRewrite the COMPLETE prompt. Exactly {beats} block(s)" + (" separated by '||'" if beats > 1 else ", no '||'") +
            ", each with headers " + ", ".join(h + ":" for h in route.sections) + " in that order." +
            "\nPlain text only.")
