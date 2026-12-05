"""Render the weekly Markdown editions as a self-contained GitHub Pages site."""
from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from datetime import date
from html import escape
from pathlib import Path
from urllib.parse import urlsplit


@dataclass
class Story:
    topic: str
    title: str
    url: str
    summary: str = ""
    why: str = ""
    actions: list[str] = field(default_factory=list)


def parse_stories(path: Path) -> list[Story]:
    """Read the line format emitted by scripts.build_digest."""
    stories: list[Story] = []
    topic = ""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            topic = line[3:].strip().title()
            if topic == "Erc8004":
                topic = "ERC-8004"
        elif line.startswith("### "):
            match = re.fullmatch(r"### \[(.*)\]\((.*)\)", line)
            if not match or not topic:
                raise ValueError(f"{path}: invalid story heading: {line}")
            stories.append(Story(topic, *match.groups()))
        elif stories:
            if line.startswith("- **Summary:** "):
                stories[-1].summary = line.removeprefix("- **Summary:** ")
            elif line.startswith("- **Why it matters:** "):
                stories[-1].why = line.removeprefix("- **Why it matters:** ")
            elif line.startswith("  - "):
                stories[-1].actions.append(line[4:])
    return stories


def page(title: str, body: str, current: str) -> str:
    nav = []
    for label, url in (("Latest issue", "index.html"), ("Archive", "archive.html")):
        active = ' aria-current="page"' if current == url else ""
        nav.append(f'<a href="{url}"{active}>{label}</a>')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · Agent Weekly</title><link rel="stylesheet" href="assets/style.css">
</head><body><a class="skip" href="#main">Skip to content</a>
<header><div class="wrap top"><a class="brand" href="index.html">
<span class="mark" aria-hidden="true"><i></i><i></i><i></i></span>digest4u</a>
<nav aria-label="Main">{''.join(nav)}</nav></div></header>
<main id="main" class="wrap">{body}</main>
<footer class="wrap"><span>Agent Weekly <em>by digest4u</em></span>
<a href="archive.html">Issue archive</a></footer></body></html>"""


def render_story(story: Story, lead: bool = False) -> str:
    try:
        source = urlsplit(story.url)
        host = source.hostname if source.scheme in ("https", "http") else None
        # Browsers can interpret backslashes and embedded credentials differently from the source label.
        if source.username is not None or re.search(r"[\\\x00-\x20\x7f]", story.url):
            host = None
    except ValueError:
        host = None
    domain = escape(host.removeprefix("www.")) if host else ""
    link = (f'<a class="source" href="{escape(story.url)}" '
            f'aria-label="Read source for {escape(story.title)}">Read source '
            '<span aria-hidden="true">↗</span></a>') if host else ""
    notes = ""
    if story.why or story.actions:
        why = f'<p>{escape(story.why)}</p>' if story.why else ""
        actions = "".join(f"<li>{escape(action)}</li>" for action in story.actions)
        follow_heading = "h3" if lead else "h4"
        follow = f"<{follow_heading}>Follow-ups</{follow_heading}><ul>{actions}</ul>" if actions else ""
        label = "Why it matters" if why else "Follow-ups"
        notes = f"<details><summary>{label}</summary>{why}{follow}</details>"
    heading = "h2" if lead else "h3"
    topic = f'<span class="topic">{escape(story.topic)}</span>' if lead else ""
    return f"""<div class="story-copy">
<div class="meta">{topic}<span>{domain}</span></div>
<{heading}>{escape(story.title)}</{heading}>
<p>{escape(story.summary)}</p>{link}{notes}</div>"""


def monday(issue: str) -> date:
    return date.fromisocalendar(int(issue[:4]), int(issue[-2:]), 1)


def issue_page(issue: str, stories: list[Story], current: str) -> str:
    start = monday(issue)
    topics = list(dict.fromkeys(story.topic for story in stories))
    metadata = f"""<div class="issue-meta"><b>Week {issue[-2:]} / {issue[:4]}</b>
<time datetime="{start}">Week of {start:%B} {start.day}, {start.year}</time>
<span>{len(stories)} stories &nbsp;·&nbsp; {len(topics)} topics</span></div>"""
    body = f"""<div class="masthead"><div><h1>Agent <em>Weekly</em></h1>
<p>A weekly digest of AI agents, tools and research.</p></div>{metadata}</div>"""
    if not stories:
        return page(issue, body + "<p>This issue has no stories.</p>", current)

    links = []
    sections = []
    for number, topic in enumerate(topics):
        group = [s for s in stories if s.topic == topic]
        anchor = f"topic-{number}"
        links.append(f'<a href="#{anchor}">{escape(topic)} <small>{len(group)}</small></a>')
        if number == 0:
            lead = f"""<article class="lead" id="{anchor}"><div class="cover">
<img src="assets/cover.webp" width="1000" height="667" alt=""></div>
{render_story(group[0], lead=True)}</article>"""
            group = group[1:]
        if group:
            section_id = "" if number == 0 else f' id="{anchor}"'
            articles = "".join(f"<article>{render_story(s)}</article>" for s in group)
            sections.append(f'<section{section_id}><h2 class="section-title">{escape(topic)}</h2>'
                            f'<div class="stories">{articles}</div></section>')
    body += f'<nav class="topics" aria-label="Topics in this issue"><b>In this issue</b>{"".join(links)}</nav>'
    return page(issue, body + lead + "".join(sections), current)


def build_site(digest: Path, assets: Path, output: Path) -> None:
    paths = sorted(digest.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9][0-9][0-9]-W[0-9][0-9].md"), reverse=True)
    if not paths:
        raise ValueError(f"No weekly editions in {digest}")
    output.mkdir(parents=True, exist_ok=True)
    shutil.copytree(assets, output / "assets", dirs_exist_ok=True)
    archive = []
    for i, path in enumerate(paths):
        issue = path.stem
        stories = parse_stories(path)
        filename = f"{issue}.html"
        current = "index.html" if i == 0 else ""
        html = issue_page(issue, stories, current)
        (output / filename).write_text(html, encoding="utf-8")
        if i == 0:
            (output / "index.html").write_text(html, encoding="utf-8")
        day = monday(issue)
        archive.append(f'<li><a href="{filename}"><b>Week {issue[-2:]} / {issue[:4]}</b>'
                       f'<span>{day:%B} {day.day}, {day.year}</span>'
                       f'<span>{len(stories)} stories <i aria-hidden="true">→</i></span></a></li>')
    body = f"""<div class="masthead"><div><h1>Issue <em>Archive</em></h1>
<p>Browse all {len(paths)} weekly editions, newest first.</p></div></div>
<ol class="archive">{''.join(archive)}</ol>"""
    (output / "archive.html").write_text(page("Issue archive", body, "archive.html"), encoding="utf-8")
    print(f"Built {len(paths)} editions in {output}")


if __name__ == "__main__":
    build_site(Path("digest"), Path("web"), Path("_site"))
