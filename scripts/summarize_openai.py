"""Summarize items using OpenAI's API."""
from __future__ import annotations

import json
import os
from typing import Any, Optional
from openai import OpenAI
from .utils import clamp, clean_ws

SYSTEM_INSTRUCTIONS = """You are a research analyst writing a weekly digest for engineers who build AI agents.
Be concrete and specific: name the product, model, version, number or date. No hype, no filler.
Report only what the item says. If the extracted text is empty or short, work from the title
and URL and say less rather than guessing.
"""

FOCUS = ("agent marketplaces and discovery, ERC-8004, reputation scoring, secure agent execution, "
         "agent payments, and trading/data agents")

USER_TEMPLATE = """Summarize the item below for the digest.

Readers care most about: {focus}. Use this only to rate relevance. Do not mention these
topics unless the item is actually about them.

Return exactly this JSON (no markdown):
{{
  "summary": "1-2 sentences: what happened or what was released, with specifics",
  "why_it_matters": "1 sentence: who this affects and what changes for them. Empty string if nothing concrete.",
  "actions": ["0-2 concrete follow-ups for an agent builder, imperative verbs. Empty list if none."],
  "relevance": 0
}}

relevance is an integer: 3 = directly about the focus topics, 2 = useful to agent builders,
1 = general AI or cloud news, 0 = unrelated.

Item:
Title: {title}
URL: {url}
Kind: {kind}
Published: {published}

Extracted text (may be empty):
{text}
"""

def summarize_item(
    title: str,
    url: str,
    kind: str = "article",
    published: str = "",
    text: str = "",
    model: Optional[str] = None,
    max_output_tokens: Optional[int] = None,
) -> dict[str, Any]:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not set. Add it as an env var (or GitHub secret).")

    model = (model or os.getenv("OPENAI_MODEL") or "gpt-4o-mini").strip()
    try:
        max_output_tokens = int(os.getenv("OPENAI_SUMMARY_TOKENS", str(max_output_tokens or 450)))
    except Exception:
        max_output_tokens = max_output_tokens or 450

    prompt = USER_TEMPLATE.format(
        focus=FOCUS,
        title=clamp(clean_ws(title), 220),
        url=url,
        kind=kind,
        published=published,
        text=clamp(clean_ws(text), 12000),
    )
    raw = _ask(api_key, model, prompt, max_output_tokens)

    data = json.loads(raw)
    data["summary"] = clean_ws(data.get("summary",""))
    data["why_it_matters"] = clean_ws(data.get("why_it_matters",""))
    actions = data.get("actions", [])
    if not isinstance(actions, list):
        actions = []
    data["actions"] = [clean_ws(str(a)) for a in actions if clean_ws(str(a))][:3]
    data["relevance"] = parse_relevance(data.get("relevance"))
    return data


def parse_relevance(value: Any) -> int:
    """Clamp the model's rating to 0-3; anything unreadable counts as 1 (general news)."""
    try:
        return max(0, min(3, int(value)))
    except (TypeError, ValueError):
        return 1


def _ask(api_key: str, model: str, prompt: str, max_output_tokens: int) -> str:
    """One Responses API call that must return a JSON object; returns its text."""
    resp = OpenAI(api_key=api_key).responses.create(
        model=model,
        instructions=SYSTEM_INSTRUCTIONS,
        input=prompt,
        text={"format": {"type": "json_object"}},
        max_output_tokens=max_output_tokens,
    )
    raw = (getattr(resp, "output_text", None) or "").strip()
    return raw or str(resp)


BRIEF_TEMPLATE = """Write the 60-second brief that opens this week's digest.

Return exactly this JSON (no markdown):
{{"brief": ["3 to 5 points, each one sentence of at most 30 words"]}}

Rules:
- Lead with what changed for people building AI agents this week, most important first.
- Merge related stories into one point. Name products, versions and numbers.
- Use only the stories below. No intro, no sign-off, no hype words.

{shipped}Stories, most relevant first:
{stories}
"""


BRIEF_MIN, BRIEF_MAX = 3, 5


def write_brief(stories: list[dict[str, Any]], shipped: int = 0, model: Optional[str] = None) -> list[str]:
    """Return the edition's brief points from its top stories: the model's non-empty
    string points, whitespace cleaned, at least BRIEF_MIN and at most BRIEF_MAX.

    Raises RuntimeError without OPENAI_API_KEY, ValueError when the answer has no list
    or fewer than BRIEF_MIN usable points. API and JSON errors propagate."""
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not set.")
    model = (model or os.getenv("OPENAI_MODEL") or "gpt-4o-mini").strip()
    listing = "\n".join(
        f"- {clamp(clean_ws(s.get('title', '')), 160)}: {clamp(clean_ws(s.get('summary', '')), 400)}"
        for s in stories)
    note = f"Also this week: {shipped} GitHub releases or commits in tracked repos.\n\n" if shipped else ""
    data = json.loads(_ask(api_key, model, BRIEF_TEMPLATE.format(shipped=note, stories=listing), 600))
    points = data.get("brief") if isinstance(data, dict) else None
    if not isinstance(points, list):
        raise ValueError("brief response has no list")
    usable = [clean_ws(p) for p in points if isinstance(p, str) and clean_ws(p)]
    if len(usable) < BRIEF_MIN:
        raise ValueError(f"brief response has {len(usable)} usable points, needs {BRIEF_MIN}")
    return usable[:BRIEF_MAX]
