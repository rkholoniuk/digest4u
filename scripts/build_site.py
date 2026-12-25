"""Render the weekly Markdown editions as a self-contained GitHub Pages site.

Pages:
  index.html          the latest edition, with a link to the week in progress
  <issue>.html        every edition; editions with tier metadata get the tiered
                      layout (importance tiers, plus the brief and the Shipped
                      table when the edition has them), editions without it keep
                      the original layout
  live.html           "This week": items not yet assigned to an edition, read
                      from data/items.jsonl, with new-since-last-visit markers
  archive.html        all editions

Standard library only.
"""
from __future__ import annotations

import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

if __package__ in (None, ""):
    # Allow running as `python3 scripts/build_site.py`.
    sys.path.append(str(Path(__file__).resolve().parents[1]))
    __package__ = "scripts"

from .build_digest import TITLES_ESCAPED
from .store import load_pipeline, read_jsonl

TOPIC_NAMES = {"Erc8004": "ERC-8004"}
TIERS = ("must", "worth", "brief", "shipped")


@dataclass
class Story:
    topic: str
    title: str
    url: str
    summary: str = ""
    why: str = ""
    actions: list[str] = field(default_factory=list)
    tier: str = ""  # must | worth | brief | shipped; empty in editions without tier metadata
    kind: str = ""  # release | commit for GitHub items
    seen: str = ""  # when the pipeline first saw it (ISO 8601)
    rank: int = 0  # position in the edition, 1 = most important; 0 when unknown


def topic_name(raw: str) -> str:
    name = raw.strip().title()
    return TOPIC_NAMES.get(name, name)


def parse_edition(path: Path) -> tuple[list[str], list[Story]]:
    """Read the line format emitted by scripts.build_digest: (brief points, stories)."""
    brief: list[str] = []
    stories: list[Story] = []
    topic = ""
    in_brief = escaped = False
    fields = {"- **Summary:** ": "summary", "- **Why it matters:** ": "why",
              "- **Tier:** ": "tier", "- **Kind:** ": "kind", "- **Seen:** ": "seen"}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() == TITLES_ESCAPED:
            escaped = True
        elif line.startswith("## "):
            in_brief = line[3:].strip().lower() == "brief"
            topic = "" if in_brief else topic_name(line[3:])
        elif in_brief:
            if line.startswith("- "):
                brief.append(line[2:].strip())
        elif line.startswith("### "):
            if escaped:  # scripts.build_digest.link_label and link_destination wrote the heading
                match = re.fullmatch(r"### \[((?:\\.|[^\\\]])*)\]\(<((?:\\.|[^\\<>])*)>\)", line)
            else:
                match = re.fullmatch(r"### \[(.*)\]\((.*)\)", line)
            if not match or not topic:
                raise ValueError(f"{path}: invalid story heading: {line}")
            title, url = match.groups()
            if escaped:  # remove the backslashes before \\ [ ] < ` in the title and \\ < > in the URL
                title = re.sub(r"\\([\\\[\]<`])", r"\1", title)
                url = re.sub(r"\\([\\<>])", r"\1", url)
            stories.append(Story(topic, title, url))
        elif stories:
            for prefix, attr in fields.items():
                if line.startswith(prefix):
                    setattr(stories[-1], attr, line.removeprefix(prefix).strip())
                    break
            else:
                if line.startswith("- **Rank:** "):
                    try:
                        stories[-1].rank = int(line.removeprefix("- **Rank:** ").strip())
                    except ValueError:
                        stories[-1].rank = 0
                if line.startswith("  - "):
                    stories[-1].actions.append(line[4:])
    for story in stories:
        if story.tier:
            # A hand-edited or unknown tier must not hide the story.
            story.tier = story.tier.lower() if story.tier.lower() in TIERS else "worth"
    return brief, stories


def parse_stories(path: Path) -> list[Story]:
    return parse_edition(path)[1]


def page(title: str, body: str, current: str, script: str = "") -> str:
    nav = []
    for label, url in (("Latest issue", "index.html"), ("This week", "live.html"), ("Archive", "archive.html")):
        active = ' aria-current="page"' if current == url else ""
        nav.append(f'<a href="{url}"{active}>{label}</a>')
    tail = f'<script src="assets/{script}" defer></script>' if script else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · Agent Weekly</title><link rel="stylesheet" href="assets/style.css">{tail}
</head><body><a class="skip" href="#main">Skip to content</a>
<header><div class="wrap top"><a class="brand" href="index.html">
<span class="mark" aria-hidden="true"><i></i><i></i><i></i></span>digest4u</a>
<nav aria-label="Main">{''.join(nav)}</nav></div></header>
<main id="main" class="wrap">{body}</main>
<footer class="wrap"><span>Agent Weekly <em>by digest4u</em></span>
<a href="archive.html">Issue archive</a></footer></body></html>"""


def source_host(url: str) -> str | None:
    """The hostname to show and link, or None when the URL is not a plain http(s) link."""
    try:
        source = urlsplit(url)
        host = source.hostname if source.scheme in ("https", "http") else None
        # Browsers can interpret backslashes and embedded credentials differently from the source label.
        if source.username is not None or re.search(r"[\\\x00-\x20\x7f]", url):
            host = None
    except ValueError:
        host = None
    return host


def hidden(text: str) -> str:
    """Plain text for screen readers only (escaped here)."""
    return f'<span class="visually-hidden">{escape(text)}</span>'


def count_tag(n: int, noun: str = "story", plural: str = "stories") -> str:
    """A section count that also reads as words: "4 stories", not a bare "4"."""
    return f"<small>{n}{hidden(' ' + (noun if n == 1 else plural))}</small>"


def linked_title(story: Story) -> str:
    title = escape(story.title)
    return f'<a href="{escape(story.url)}">{title}</a>' if source_host(story.url) else title


def first_sentence(text: str) -> str:
    """The summary's first sentence; the whole summary when no safe break exists.
    A sentence ends at ! or ? before any word, and at a full stop before a capital,
    digit, quote or bracket; a closing quote or bracket right after the mark stays in it.
    Initials ("The U.S.", "J.") and known abbreviations ("Inc.", "Dec.") do not end it;
    decimals ("2.0") never match because a break needs a space after the stop."""
    text = text.strip()
    for match in re.finditer(r"[!?][\"”’')\]]*(?=\s+\S)|\.[\"”’')\]]*(?=\s+[A-Z0-9\"“‘(])", text):
        end = match.end()
        word = text[:end].rsplit(None, 1)[-1].lower().rstrip("\"”’')]")
        if word not in ABBREVIATIONS and not re.fullmatch(r"(?:[a-z]\.)+", word):
            return text[:end]
    return text


ABBREVIATIONS = {"inc.", "ltd.", "corp.", "co.", "vs.", "e.g.", "i.e.", "etc.", "mr.", "ms.", "dr.", "st.", "no.",
                 "approx.", "fig.", "vol.", "pp.", "jan.", "feb.", "mar.", "apr.", "jun.", "jul.", "aug.",
                 "sep.", "sept.", "oct.", "nov.", "dec."}


def render_story(story: Story, lead: bool = False, topic: bool = False, heading: str = "") -> str:
    host = source_host(story.url)
    domain = escape(host.removeprefix("www.")) if host else ""
    notes = ""
    if story.why or story.actions:
        why = f'<p>{escape(story.why)}</p>' if story.why else ""
        actions = "".join(f"<li>{escape(action)}</li>" for action in story.actions)
        level = int((heading or ("h2" if lead else "h3"))[1])
        follow_heading = f"h{min(level + 1, 6)}"
        follow = f"<{follow_heading}>Follow-ups</{follow_heading}><ul>{actions}</ul>" if actions else ""
        label = "Why it matters" if why else "Follow-ups"
        notes = f"<details><summary>{label}{hidden(': ' + story.title)}</summary>{why}{follow}</details>"
    heading = heading or ("h2" if lead else "h3")
    label = f'<span class="topic">{escape(story.topic)}</span>' if lead or topic else ""
    return f"""<div class="story-copy">
<div class="meta">{label}<span>{domain}</span></div>
<{heading}>{linked_title(story)}</{heading}>
<p>{escape(story.summary)}</p>{notes}</div>"""


def render_line(story: Story) -> str:
    """One-line entry: topic, source and the linked title."""
    host = source_host(story.url)
    title = linked_title(story)
    domain = f"<span>{escape(host.removeprefix('www.'))}</span>" if host else ""
    seen = f' data-seen="{escape(story.seen)}"' if story.seen else ""
    return (f'<li{seen}><div class="meta"><span class="topic-name">{escape(story.topic)}</span>{domain}</div>'
            f'<p>{title}</p></li>')


def render_compact(story: Story, topic: bool = False) -> str:
    """Linked headline and one sentence: stories worth reading but not worth a full card."""
    host = source_host(story.url)
    label = f'<span class="topic-name">{escape(story.topic)}</span>' if topic else ""
    domain = f"<span>{escape(host.removeprefix('www.'))}</span>" if host else ""
    return (f'<li><div class="meta">{label}{domain}</div><h3>{linked_title(story)}</h3>'
            f'<p>{escape(first_sentence(story.summary))}</p></li>')


def repo_of(url: str) -> str:
    """owner/repo for a GitHub URL, else the hostname."""
    host = source_host(url) or ""
    if host == "github.com":
        parts = [p for p in urlsplit(url).path.split("/") if p]
        if len(parts) >= 2:
            return f"{parts[0]}/{parts[1]}"
    return host.removeprefix("www.")


def short_date(value: str) -> str:
    try:
        day = datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        return ""
    return f"{day:%b} {day.day}"


def shipped_table(stories: list[Story]) -> str:
    rows = []
    for s in stories:
        change = escape(s.title)
        if source_host(s.url):
            change = f'<a href="{escape(s.url)}">{change}</a>'
        kind = "Release" if s.kind == "release" else "Commit"
        seen = escape(short_date(s.seen))
        # Phones hide the Type and Seen columns; this line shows them under the change instead.
        sub = f'<span class="sub">{kind}{" · " + seen if seen else ""}</span>'
        rows.append(f"<tr><th scope=\"row\">{escape(repo_of(s.url))}</th><td>{change}{sub}</td>"
                    f"<td>{kind}</td><td class=\"num\">{seen}</td></tr>")
    return ('<div class="table-scroll"><table class="shipped" aria-labelledby="shipped-title"><thead><tr>'
            '<th scope="col">Repository</th>'
            '<th scope="col">Change</th><th scope="col">Type</th><th scope="col">Seen</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def monday(issue: str) -> date:
    return date.fromisocalendar(int(issue[:4]), int(issue[-2:]), 1)


def long_date(day: date, year: bool = False) -> str:
    return f"{day:%A}, {day:%B} {day.day}" + (f", {day.year}" if year else "")


def covered(issue: str) -> str:
    """The Monday–Sunday before the issue date, as a date range."""
    end = monday(issue) - timedelta(days=1)
    start = end - timedelta(days=6)
    if start.year != end.year:
        return f"{start:%B} {start.day}, {start.year} – {end:%B} {end.day}, {end.year}"
    if start.month != end.month:
        return f"{start:%B} {start.day} – {end:%B} {end.day}, {end.year}"
    return f"{start:%B} {start.day}–{end.day}, {end.year}"


def coverage_known(issue: str, stories: list[Story]) -> bool:
    """True when every story was collected in the Monday–Sunday before the issue date.
    Editions without collection dates, and rebuilt or catch-up editions that hold
    stories from other days, are labelled by their week instead."""
    start, end = (monday(issue) - timedelta(days=7)).isoformat(), monday(issue).isoformat()
    return bool(stories) and all(start <= s.seen[:10] < end for s in stories)


def week_of(issue: str) -> str:
    day = monday(issue)
    return f"Week of {day:%B} {day.day}, {day.year}"


def masthead(issue: str, stories: list[Story]) -> str:
    # The issue date is nominal: the Monday of the ISO week. A late build keeps it.
    day = monday(issue)
    n = len(stories)
    if coverage_known(issue, stories):
        dates = (f'<b>Issue of <time datetime="{day}">{long_date(day, year=True)}</time></b>\n'
                 f'<span>Stories from {covered(issue)}</span>')
    else:
        dates = f'<b><time datetime="{day}">{week_of(issue)}</time></b>'
    metadata = f"""<div class="issue-meta">{dates}
<span>{n} {"story" if n == 1 else "stories"}</span></div>"""
    return f"""<div class="masthead"><div><h1>Agent <em>Weekly</em></h1>
<p>A weekly digest of AI agents, tools and research.</p></div>{metadata}</div>"""


def live_banner(live: dict | None) -> str:
    if not live or not live["count"]:
        return ""
    n = live["count"]
    state = "waiting" if live["pending"] else "collected so far"
    return (f'<a class="live-banner" href="live.html"><b>Next issue · {live["next"]}</b>'
            f'<span>{n} {"story" if n == 1 else "stories"} {state}</span>'
            '<span class="go" aria-hidden="true">→</span></a>')


def lead_article(story: Story, anchor: str = "", heading: str = "") -> str:
    ident = f' id="{anchor}"' if anchor else ""
    return f"""<article class="lead"{ident}><div class="cover">
<img src="assets/cover.webp" width="1000" height="667" alt=""></div>
{render_story(story, lead=True, heading=heading)}</article>"""


def legacy_issue_body(stories: list[Story]) -> str:
    """Layout for editions before importance tiers existed."""
    topics = list(dict.fromkeys(story.topic for story in stories))
    links, sections, lead = [], [], ""
    for number, topic in enumerate(topics):
        group = [s for s in stories if s.topic == topic]
        anchor = f"topic-{number}"
        links.append(f'<a href="#{anchor}">{escape(topic)} {count_tag(len(group))}</a>')
        if number == 0:
            lead = lead_article(group[0], anchor)
            group = group[1:]
        if group:
            section_id = "" if number == 0 else f' id="{anchor}"'
            articles = "".join(f"<article>{render_story(s)}</article>" for s in group)
            sections.append(f'<section{section_id}><h2 class="section-title">{escape(topic)}</h2>'
                            f'<div class="stories">{articles}</div></section>')
    nav = f'<nav class="topics" aria-label="Topics in this issue"><b>In this issue</b>{"".join(links)}</nav>'
    return nav + lead + "".join(sections)


def tiered_issue_body(brief: list[str], stories: list[Story]) -> str:
    must = sorted((s for s in stories if s.tier == "must"), key=lambda s: s.rank or 10**6)
    worth = [s for s in stories if s.tier in ("worth", "")]
    briefs = [s for s in stories if s.tier == "brief"]
    shipped = [s for s in stories if s.tier == "shipped"]
    must_title = "Must read"
    if not must and worth:
        top = min(worth, key=lambda s: s.rank or 10**6)  # every issue opens with its best story
        must, worth = [top], [s for s in worth if s is not top]
        must_title = "Top story"

    links, parts = [], []
    if brief:
        points = "".join(f"<li>{escape(p)}</li>" for p in brief)
        parts.append(f'<section class="brief" aria-labelledby="brief-title">'
                     f'<h2 id="brief-title">The week in <em>60 seconds</em></h2><ol role="list">{points}</ol></section>')
    if must:
        links.append(f'<a href="#must-read">{must_title} {count_tag(len(must))}</a>')
        rest = "".join(f"<article>{render_story(s, topic=True)}</article>" for s in must[1:])
        grid = f'<div class="stories">{rest}</div>' if rest else ""
        parts.append(f'<section class="must" id="must-read"><h2 class="section-title">{must_title}</h2>'
                     f'{lead_article(must[0], heading="h3")}{grid}</section>')
    # Topics with several stories keep their own section; single stories share one.
    topics = list(dict.fromkeys(s.topic for s in worth))
    grouped = [t for t in topics if sum(s.topic == t for s in worth) > 1]
    for number, topic in enumerate(grouped):
        group = [s for s in worth if s.topic == topic]
        anchor = f"topic-{number}"
        links.append(f'<a href="#{anchor}">{escape(topic)} {count_tag(len(group))}</a>')
        parts.append(f'<section id="{anchor}"><h2 class="section-title">{escape(topic)}</h2>'
                     f'<ul class="compact" role="list">{"".join(render_compact(s) for s in group)}</ul></section>')
    singles = [s for s in worth if s.topic not in grouped]
    if singles:
        title = "Also worth reading" if grouped else "Worth reading"
        links.append(f'<a href="#worth-reading">{title} {count_tag(len(singles))}</a>')
        parts.append(f'<section id="worth-reading"><h2 class="section-title">{title}</h2><ul class="compact" '
                     f'role="list">{"".join(render_compact(s, topic=True) for s in singles)}</ul></section>')
    if briefs:
        links.append(f'<a href="#in-brief">In brief {count_tag(len(briefs))}</a>')
        parts.append(f'<section id="in-brief"><h2 class="section-title">In brief</h2>'
                     f'<ul class="lines" role="list">{"".join(render_line(s) for s in briefs)}</ul></section>')
    if shipped:
        links.append(f'<a href="#shipped">Shipped {count_tag(len(shipped), "change", "changes")}</a>')
        parts.append(f'<section id="shipped"><h2 class="section-title" id="shipped-title">Shipped</h2>'
                     f'{shipped_table(shipped)}</section>')
    nav = f'<nav class="topics" aria-label="Sections in this issue"><b>In this issue</b>{"".join(links)}</nav>'
    head, body = (parts[0], parts[1:]) if brief else ("", parts)
    return head + nav + "".join(body)


def issue_page(issue: str, stories: list[Story], current: str, brief: list[str] | None = None,
               live: dict | None = None) -> str:
    body = masthead(issue, stories) + live_banner(live)
    title = f"Issue of {monday(issue):%B} {monday(issue).day}, {monday(issue).year}"
    if not stories:
        return page(title, body + "<p>This issue has no stories.</p>", current)
    if any(s.tier for s in stories):
        body += tiered_issue_body(brief or [], stories)
    else:
        body += legacy_issue_body(stories)
    return page(title, body, current)


# ---- This week (live) ----

def load_live(items_path: Path | None, now: datetime, editions: set[str] | frozenset = frozenset(),
              pipeline_path: Path | None = None) -> dict:
    """Items not yet in an edition, plus the dates the page shows.
    `editions` names the editions that exist, e.g. {"2026-W51"}; pipeline_path is
    data/pipeline.json, where run_weekly records last_collect and last_build_week."""
    week_start = (now - timedelta(days=now.weekday())).date()
    state = load_pipeline(pipeline_path) if pipeline_path else {}
    items = []
    if items_path and items_path.exists():
        items = [item for item in read_jsonl(items_path) if item.get("edition") is None]
    items.sort(key=lambda it: (it.get("first_seen") or "", it.get("relevance") or 0), reverse=True)
    # Items from before this Monday are listed apart. While this Monday's issue has not
    # been written (its build is late or failed), they are its candidates and it is the
    # next issue. Once the file exists the issue counts as out, even if its build then
    # failed before saving the assignments; the next run's rebuild assigns them.
    cutoff = week_start.isoformat()
    current = [it for it in items if (it.get("first_seen") or "")[:10] >= cutoff]
    earlier = [it for it in items if (it.get("first_seen") or "")[:10] < cutoff]
    year, week, _ = now.isocalendar()
    this_week = f"{year}-W{week:02d}"
    pending = bool(earlier) and this_week not in editions and state.get("last_build_week") != this_week
    next_issue = week_start if pending else week_start + timedelta(days=7)
    return {"items": current, "earlier": earlier, "pending": pending,
            "count": len(earlier) if pending else len(current), "today": now.date(),
            # Newest story in this build: what "new since your last visit" compares against.
            # Not the build time, which can be later than a collect run still in progress.
            "built": max((it.get("first_seen") or "" for it in items), default=""),
            "week_start": week_start, "collected": last_collect(state),
            "next": long_date(next_issue)}


def last_collect(state: dict) -> datetime | None:
    """last_collect from data/pipeline.json (see run_weekly.collect), or None when none is recorded."""
    value = state.get("last_collect")
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc) if value else None
    except (TypeError, ValueError):
        return None


def item_story(it: dict) -> Story:
    return Story(topic=topic_name(it.get("bucket") or "other"), title=it.get("title") or "(untitled)",
                 url=it.get("url") or "", summary=it.get("summary") or "", why=it.get("why_it_matters") or "",
                 actions=list(it.get("actions") or []), kind=it.get("kind") or "", seen=it.get("first_seen") or "")


def week_strip(today: date, week_start: date, counts: dict[str, int]) -> str:
    """Mon–Sun. Days with stories link to their section. live.js moves "today" to the reader's date."""
    cells = []
    for offset in range(7):
        day = week_start + timedelta(days=offset)
        state = "today" if day == today else ("past" if day < today else "")
        current = ' aria-current="date"' if day == today else ""
        n = counts.get(day.isoformat(), 0)
        inner = (f'<abbr title="{day:%A}">{day:%a}</abbr><span>{day.day}</span>'
                 + (count_tag(n) if n else ""))
        cell = (f'<a href="#day-{day.isoformat()}">{inner}</a>' if n
                else f'<div>{inner}</div>')
        cells.append(f'<li class="{state}" data-day="{day.isoformat()}"{current}>{cell}</li>')
    return f'<ol class="week" role="list" aria-label="Days of this week">{"".join(cells)}</ol>'


def live_page(live: dict) -> str:
    """Dates are rendered for the build day; live.js relabels them for the reader's own date."""
    today, start = live["today"], live["week_start"]
    day_number = (today - start).days + 1
    collected = live["collected"]
    n = live["count"]
    meta = f"""<div class="issue-meta"><b data-day-count>Day {day_number} of 7</b>
<span>Next issue {escape(live["next"])}</span>
<span>{n} {"story" if n == 1 else "stories"} {"waiting" if live["pending"] else "so far"}</span></div>"""
    # live.js relabels this for the reader's time zone and warns when it is old.
    updated = (f' <span data-updated="{collected.isoformat(timespec="seconds")}">Last collected {collected:%B} '
               f'{collected.day}, {collected:%H:%M} UTC.</span>' if collected else "")
    following = start + timedelta(days=7)
    # While this Monday's issue is pending, this week's stories are for the issue after it.
    after = (f" Stories from this week are candidates for the issue of {long_date(following)}."
             if live["pending"] else "")
    body = f"""<div class="masthead"><div><h1>This <em>Week</em></h1>
<p>Stories not in an issue yet, newest first, by UTC day.{after}{updated}</p></div>{meta}</div>"""

    by_day: dict[str, list[dict]] = {}
    for it in live["items"]:
        by_day.setdefault((it.get("first_seen") or "")[:10], []).append(it)
    body += week_strip(today, start, {k: len(v) for k, v in by_day.items()})
    # Always present, so filling it in does not move the page.
    body += (f'<p class="new-status" data-new-status data-built="{escape(live["built"])}">'
             'Stories that arrive after your visit are marked New.</p>')
    if not live["items"]:
        body += ('<p class="empty">Nothing collected yet this week. The pipeline collects once a day; '
                 'stories appear here after a run finds them.</p>')

    for day_key, group in by_day.items():
        try:
            day = date.fromisoformat(day_key)
            label = f'<time datetime="{day}">{long_date(day)}</time>'
            ident = f' id="day-{day}"'
        except ValueError:
            label, ident = "Earlier", ""
        cards = [it for it in group if it.get("kind") not in ("release", "commit")
                 and (it.get("relevance") is None or it["relevance"] >= 2)]
        lines = [it for it in group if it not in cards]
        articles = "".join(f'<article data-seen="{escape(it.get("first_seen") or "")}">'
                           f'{render_story(item_story(it), topic=True)}</article>' for it in cards)
        section = f'<section class="day"{ident}><h2 class="section-title">{label} {count_tag(len(group))}</h2>'
        if articles:
            section += f'<div class="stories">{articles}</div>'
        if lines:
            section += (f'<ul class="lines" role="list">{"".join(render_line(item_story(it)) for it in lines)}'
                        '</ul>')
        body += section + "</section>"
    if live["earlier"]:
        lines = "".join(render_line(item_story(it)) for it in live["earlier"])
        if live["pending"]:
            title = f"Waiting for the issue of {start:%B} {start.day}"
            note = (f"Collected before Monday. They are candidates for the issue of {long_date(start)}, "
                    "which has not been built yet.")
        else:
            title = "Not in an issue yet"
            note = "Collected before Monday and not in an issue yet. The next build considers them for its issue."
        body += (f'<section class="day"><h2 class="section-title">{title} {count_tag(len(live["earlier"]))}</h2>'
                 f'<p class="note">{note}</p><ul class="lines" role="list">{lines}</ul></section>')
    return page("This week", body, "live.html", "live.js")


def build_site(digest: Path, assets: Path, output: Path, items_path: Path | None = None,
               now: datetime | None = None, pipeline_path: Path | None = None) -> None:
    paths = sorted(digest.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9][0-9][0-9]-W[0-9][0-9].md"), reverse=True)
    if not paths:
        raise ValueError(f"No weekly editions in {digest}")
    output.mkdir(parents=True, exist_ok=True)
    shutil.copytree(assets, output / "assets", dirs_exist_ok=True)
    live = load_live(items_path, now or datetime.now(timezone.utc), {path.stem for path in paths}, pipeline_path)
    (output / "live.html").write_text(live_page(live), encoding="utf-8")
    archive = []
    for i, path in enumerate(paths):
        issue = path.stem
        brief, stories = parse_edition(path)
        filename = f"{issue}.html"
        current = "index.html" if i == 0 else ""
        html = issue_page(issue, stories, current, brief, live if i == 0 else None)
        (output / filename).write_text(html, encoding="utf-8")
        if i == 0:
            (output / "index.html").write_text(html, encoding="utf-8")
        if coverage_known(issue, stories):
            label, sub = covered(issue), f"Issue of {long_date(monday(issue), year=True)}"
        else:
            label, sub = week_of(issue), f"Week {int(issue[-2:])}, {issue[:4]}"
        archive.append(f'<li><a href="{filename}"><b>{label}</b><span>{sub}</span>'
                       f'<span>{len(stories)} {"story" if len(stories) == 1 else "stories"} '
                       '<i aria-hidden="true">→</i></span></a></li>')
    body = f"""<div class="masthead"><div><h1>Issue <em>Archive</em></h1>
<p>Browse all {len(paths)} weekly editions, newest first.</p></div></div>
<ol class="archive">{''.join(archive)}</ol>"""
    (output / "archive.html").write_text(page("Issue archive", body, "archive.html"), encoding="utf-8")
    shown = len(live["items"]) + len(live["earlier"])
    print(f"Built {len(paths)} editions and this week's page ({shown} {'story' if shown == 1 else 'stories'}) "
          f"in {output}")


if __name__ == "__main__":
    build_site(Path("digest"), Path("web"), Path("_site"), Path("data/items.jsonl"),
               pipeline_path=Path("data/pipeline.json"))
