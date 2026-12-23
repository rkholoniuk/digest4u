"""
Build a weekly digest markdown file from analyzed items.

Format (read back by scripts.build_site.parse_edition):

    # Weekly Agent Digest — 2026-W51
    <!-- titles: escaped -->       TITLES_ESCAPED: titles and URLs are escaped (absent in older editions)
    **Scorecard:** ...
    ## Brief                       optional, the 60-second brief
    - One bullet per point
    ## SECURITY                    one section per topic
    ### [Title](<url>)
    - **Tier:** must               must | worth | brief | shipped (absent in older editions)
    - **Rank:** 1                  position in the whole edition, 1 = most important
    - **Kind:** release            only for GitHub releases and commits
    - **Seen:** 2026-12-14T06:00:00+00:00
    - **Summary:** ...
    - **Why it matters:** ...
    - **Follow-ups:**
      - ...
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .analyze import assign_tiers
from .utils import clean_ws

# Marks an edition written with link_label and link_destination (an HTML comment: GitHub hides it).
TITLES_ESCAPED = "<!-- titles: escaped -->"

TOPIC_ORDER = ["erc8004", "market", "skills", "payments", "security", "trading",
               "research", "products", "cloud", "company news", "other"]


def iso_week_path(now: datetime | None = None) -> Path:
    """Return a Path for the current ISO week, e.g. digest/2024/2024-W24.md"""
    now = now or datetime.now(timezone.utc)
    year, week, _ = now.isocalendar()
    return Path(f"digest/{year}/{year}-W{week:02d}.md")


def md_escape(s: str) -> str:
    """Keep a value on one Markdown line: every line separator becomes a space."""
    return clean_ws(s)


def link_label(s: str) -> str:
    """A title as a Markdown link label: a backslash before \\ [ ] < and ` so a title
    cannot close the label, start another link or open a code span.
    scripts.build_site.parse_edition removes these backslashes in editions marked TITLES_ESCAPED."""
    return re.sub(r"([\\\[\]<`])", r"\\\1", md_escape(s))


def link_destination(url: str) -> str:
    """A URL as an angle-delimited Markdown link destination, so a parenthesis cannot end it:
    a backslash before \\ < and >, and the line separators that str.splitlines() honours
    percent-encoded so the heading stays on one line.
    scripts.build_site.parse_edition removes the brackets and backslashes in editions marked TITLES_ESCAPED."""
    url = re.sub(r"[\n\r\x0b\x0c\x1c-\x1e\x85\u2028\u2029]", lambda m: quote(m.group()), url)
    return "<" + re.sub(r"([\\<>])", r"\\\1", url) + ">"


def story_lines(it: dict[str, Any]) -> list[str]:
    title = link_label(it.get("title", "(untitled)"))
    lines = [f"### [{title}]({link_destination(it.get('url') or '')})"]  # save_items stores a missing URL as null
    if it.get("tier"):
        lines.append(f"- **Tier:** {it['tier']}")
        lines.append(f"- **Rank:** {it['rank']}")
    if it.get("kind") in ("release", "commit"):
        lines.append(f"- **Kind:** {it['kind']}")
    if it.get("first_seen"):
        lines.append(f"- **Seen:** {it['first_seen']}")
    for label, key in (("Summary", "summary"), ("Why it matters", "why_it_matters")):
        if md_escape(it.get(key, "")):
            lines.append(f"- **{label}:** {md_escape(it[key])}")
    actions = [md_escape(str(a)) for a in (it.get("actions") or [])[:3] if md_escape(str(a))]
    if actions and it.get("tier") not in ("brief", "shipped"):
        lines.append("- **Follow-ups:**")
        lines.extend(f"  - {a}" for a in actions)
    return lines


def story_key(it: dict[str, Any]) -> tuple:
    return it.get("id"), it.get("url")


def topic_groups(items: list[dict[str, Any]], buckets: dict[str, list[dict[str, Any]]],
                 published: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Each published story once, under the topic of a bucket that lists it, in published order.
    Bucket entries that are the published story objects are matched first, so those stay in
    their own topic. A bucket entry that is a copy then takes the first unplaced published
    story with its story_key, in bucket order: a copy with a unique key lands in its own
    topic, but copies whose keys collide or are missing can trade topics."""
    position = {id(it): n for n, it in enumerate(published)}
    originals = {id(it) for it in items}
    placed: set[int] = set()
    groups: dict[str, list[int]] = {theme: [] for theme in buckets}

    def place(theme: str, n: int | None) -> None:
        if n is not None and n not in placed:
            placed.add(n)
            groups[theme].append(n)

    for theme, members in buckets.items():
        for it in members:
            place(theme, position.get(id(it)))
    for theme, members in buckets.items():
        for it in members:
            if id(it) not in originals:
                place(theme, next((n for n, story in enumerate(published)
                                   if n not in placed and story_key(story) == story_key(it)), None))
    return {theme: [published[n] for n in sorted(ns)] for theme, ns in groups.items()}


def build_digest(items: list[dict[str, Any]], buckets: dict[str, list[dict[str, Any]]],
                 brief: list[str] | None = None, path: Path | None = None,
                 published: list[dict[str, Any]] | None = None) -> Path:
    """Write an edition (this week's unless `path` is given) and point digest/README.md at it.
    `published` is the result of assign_tiers(items) when the caller already has it."""
    p = path or iso_week_path()
    p.parent.mkdir(parents=True, exist_ok=True)

    if published is None:
        published = assign_tiers(items)
    topics = [t for t in TOPIC_ORDER if t in buckets] + sorted(set(buckets) - set(TOPIC_ORDER))

    lines = [f"# Weekly Agent Digest — {p.stem}", "", TITLES_ESCAPED, "",
             f"**Scorecard:** New items: {len(items)} | Included: {len(published)} | Clusters: {len(buckets)}", ""]
    points = [md_escape(b) for b in (brief or []) if md_escape(b)]
    if points:
        lines += ["## Brief", ""] + [f"- {b}" for b in points] + [""]
    groups = topic_groups(items, buckets, published)
    for theme in topics:
        group = groups[theme]
        if not group:
            continue
        lines += [f"## {theme.upper()}", ""]
        for it in group:
            lines += story_lines(it) + [""]
        lines.append("")

    p.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    readme = Path("digest/README.md")
    rel = p.relative_to(Path("digest"))
    readme.write_text(f"Latest: [{p.stem}]({rel.as_posix()})\n", encoding="utf-8")
    return p
