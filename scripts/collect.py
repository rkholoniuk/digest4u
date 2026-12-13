"""Collect items from RSS/Atom feeds and GitHub, reporting the health of every source."""
from __future__ import annotations

import calendar
import os
from datetime import datetime, timezone
from typing import Any, Callable

import feedparser
import requests

from .utils import clean_ws, sha256

USER_AGENT = "digest4u-collector/1.0"
TIMEOUT = 30


class SourceError(Exception):
    """A source answered, but not with anything we can use."""


def _iso(struct) -> str:
    if not struct:
        return ""
    return datetime.fromtimestamp(calendar.timegm(struct), timezone.utc).isoformat()


def collect_rss(url: str) -> list[dict[str, Any]]:
    r = requests.get(url, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    feed = feedparser.parse(r.content)
    entries = getattr(feed, "entries", None) or []
    if not entries:
        # A moved feed often answers 200 with an HTML page that parses to nothing.
        kind = r.headers.get("content-type", "unknown content type")
        raise SourceError(f"no feed entries ({kind})")
    items: list[dict[str, Any]] = []
    for e in entries:
        link = e.get("link")
        if not link:
            continue
        items.append({
            "id": sha256(link),
            "source": url,
            "title": clean_ws(e.get("title") or ""),
            "url": link,
            "published": _iso(e.get("published_parsed") or e.get("updated_parsed"))
                         or e.get("published") or e.get("updated") or "",
            "kind": "article",
        })
    return items


def _gh_get(path: str, **params: Any) -> Any:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT}
    token = os.getenv("GITHUB_TOKEN", "")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    r = requests.get(f"https://api.github.com{path}", params=params, headers=headers, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def github_releases(repo: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for rel in _gh_get(f"/repos/{repo}/releases", per_page=30):
        url = rel.get("html_url")
        if not url:
            continue
        out.append({
            "id": sha256(url),
            "source": f"github:{repo}:releases",
            "title": clean_ws(rel.get("name") or rel.get("tag_name") or "release"),
            "url": url,
            "published": rel.get("published_at") or "",
            "kind": "release",
        })
    return out


def github_commits(repo: str, branch: str = "main") -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in _gh_get(f"/repos/{repo}/commits", sha=branch, per_page=30):
        url = c.get("html_url")
        if not url:
            continue
        msg = (c.get("commit", {}).get("message") or "").split("\n")[0]
        out.append({
            "id": sha256(url),
            "source": f"github:{repo}:commits",
            "title": clean_ws(msg)[:180],
            "url": url,
            "published": c.get("commit", {}).get("author", {}).get("date") or "",
            "kind": "commit",
        })
    return out


def _collector(source: dict[str, Any]) -> Callable[[], list[dict[str, Any]]]:
    t = source.get("type")
    if t == "rss":
        return lambda: collect_rss(source["url"])
    if t == "github_releases":
        return lambda: github_releases(source["repo"])
    if t == "github_commits":
        return lambda: github_commits(source["repo"], source.get("branch", "main"))
    raise SourceError(f"unknown source type: {t!r}")


def _describe(exc: Exception) -> str:
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return f"HTTP {exc.response.status_code}"
    return f"{type(exc).__name__}: {exc}"[:300]


def collect_all(cfg: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (items, reports). One failing source never stops the others."""
    items: list[dict[str, Any]] = []
    reports: list[dict[str, Any]] = []
    for source in cfg.get("rss", []) or []:
        name = source.get("name") or source.get("url") or source.get("repo") or "unnamed"
        try:
            found = _collector(source)()
        except Exception as exc:  # report every failure and keep collecting
            reports.append({"name": name, "ok": False, "count": 0, "error": _describe(exc)})
            continue
        reports.append({"name": name, "ok": True, "count": len(found), "error": ""})
        items.extend(found)
    return items, reports
