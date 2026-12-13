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

    client = OpenAI(api_key=api_key)

    prompt = USER_TEMPLATE.format(
        focus=FOCUS,
        title=clamp(clean_ws(title), 220),
        url=url,
        kind=kind,
        published=published,
        text=clamp(clean_ws(text), 12000),
    )

    # Use Responses API (recommended for new projects)
    resp = client.responses.create(
        model=model,
        instructions=SYSTEM_INSTRUCTIONS,
        input=prompt,
        text={"format": {"type": "json_object"}},
        max_output_tokens=max_output_tokens,
    )

    # Python SDK convenience: aggregated output text (JSON string here)
    raw = getattr(resp, "output_text", None) or ""
    raw = raw.strip()
    if not raw:
        # Fallback: best-effort in case SDK changes
        raw = str(resp)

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
