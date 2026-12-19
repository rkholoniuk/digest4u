"""
Docstring for scripts.analyze
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any
from urllib.parse import urlsplit


# Prefer an explicit subject in the headline over the publisher's broader section.
THEMES = {
    "erc8004": r"erc[ -]?8004|8004\.org",
    "security": (r"security|cybersecurity|securing|vulnerabilit(?:y|ies)|attestations?|enclaves?|"
                 r"credentials?|access control|trusted access|private keys?|api keys?|key gates?|"
                 r"provenance|watermark(?:s|ing)?|phishing|malware|scams?|passkeys?|tee|hsm"),
    "payments": r"x402|payments?|micropayments?|stablecoins?|usdc",
    "trading": (r"trading|traders?|order[ -]?books?|perpetuals?|perps?|funding rates?|"
                r"implied volatility|options trading|yield farming"),
    "market": r"marketplaces?|agent director(?:y|ies)|agent discovery",
    "skills": r"skills?|mcp|openclaw|agent cards?|tool calling",
    "research": r"research|benchmarks?|evaluat(?:ing|ion|ions)|model attribution|rlhf",
}

# Section paths are fallbacks for headlines with no clear topic.
SECTIONS = {
    "github.com": {
        "/erc-8004/": "erc8004",
        "/bankrbot/skills/": "skills",
        "/bankrbot/openclaw-skills/": "skills",
    },
    "blog.google": {
        "/company-news/": "company news",
        "/alphabet/": "company news",
        "/waze/": "products",
        "/innovation-and-ai/infrastructure-and-cloud/": "cloud",
        "/innovation-and-ai/technology/safety-security/": "security",
        "/innovation-and-ai/technology/research/": "research",
        "/innovation-and-ai/products/": "products",
        "/innovation-and-ai/models-and-research/gemini-models/": "products",
        "/innovation-and-ai/models-and-research/google-labs/": "products",
        "/innovation-and-ai/models-and-research/": "research",
        "/innovation-and-ai/google-labs/": "products",
        "/products-and-platforms/": "products",
        "/products/": "products",
    },
    "aws.amazon.com": {"/blogs/aws/": "cloud", "/blogs/machine-learning/": "cloud"},
    "www.microsoft.com": {"/en-us/research/": "research"},
}

def bucket_item(title: str, url: str) -> str:
    """Classify a headline by whole terms, then by a known publisher section."""
    for theme, terms in THEMES.items():
        if re.search(r"\b(?:" + terms + r")\b", title or "", re.IGNORECASE):
            return theme
    try:
        source = urlsplit(url or "")
        sections = SECTIONS.get(source.hostname, {})
    except ValueError:
        return "other"
    for prefix, theme in sections.items():
        if source.path.lower().startswith(prefix):
            return theme
    return "other"

def score_item(kind: str, bucket: str, title: str, relevance: int | None = None) -> float:
    """Assign a score from the summarizer's relevance rating, then kind, bucket and title."""
    base = 1.0 + (relevance or 0)
    if kind == "release":
        base += 1.5
    elif kind == "commit":
        base += 1.0
    if bucket != "other":
        base += 1.0
    if "erc-8004" in (title or "").lower():
        base += 0.5
    return base

def analyze(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Analyze items and assign them to buckets with scores."""
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in items:
        b = bucket_item(it.get("title",""), it.get("url",""))
        it["bucket"] = b
        it["score"] = score_item(it.get("kind",""), b, it.get("title",""), it.get("relevance"))
        buckets[b].append(it)

    for b in buckets:
        buckets[b].sort(key=lambda x: (x.get("score",0), x.get("published","")), reverse=True)

    return {"buckets": buckets, "items": items}


# How many stories each tier may show per edition / per topic.
MUST_READ = 3
WORTH_PER_TOPIC = 6
BRIEF_PER_TOPIC = 10
SHIPPED_PER_TOPIC = 8
SHIPPED_KINDS = ("release", "commit")


def rank_key(it: dict[str, Any]) -> tuple:
    """Relevance first (unrated items count as 2, "useful"), then score, then newest first.
    first_seen is ISO 8601, so it sorts by time; published is often RFC 2822 and does not."""
    relevance = it.get("relevance")
    return (2 if relevance is None else relevance, it.get("score") or 0, it.get("first_seen") or "")


def assign_tiers(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Set each item's "tier" and return the items to publish, best first.

    shipped  GitHub releases and commits, shown as a table
    must     the top articles rated relevant (relevance >= 2)
    worth    other relevant articles, and migrated items that have no rating
    brief    everything else, one line each
    Items over a topic's limit are left out of the edition.
    """
    ranked = sorted(items, key=rank_key, reverse=True)
    published, counts, must = [], defaultdict(int), 0
    limits = {"worth": WORTH_PER_TOPIC, "brief": BRIEF_PER_TOPIC, "shipped": SHIPPED_PER_TOPIC}
    for it in ranked:
        relevance = it.get("relevance")
        if it.get("kind") in SHIPPED_KINDS:
            tier = "shipped"
        elif relevance is not None and relevance >= 2 and must < MUST_READ:
            tier = "must"
            must += 1
        elif relevance is None or relevance >= 2:
            tier = "worth"
        else:
            tier = "brief"
        if tier == "worth" and counts[(it.get("bucket"), tier)] >= WORTH_PER_TOPIC:
            tier = "brief"  # a crowded topic spills into In brief rather than vanishing
        if tier != "must":
            key = (it.get("bucket"), tier)
            if counts[key] >= limits[tier]:
                it["tier"] = None
                continue
            counts[key] += 1
        it["tier"] = tier
        it["rank"] = len(published) + 1
        published.append(it)
    return published
