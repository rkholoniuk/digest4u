"""Run the digest pipeline.

    python scripts/run_weekly.py           # auto (the daily job): collect, then build this
                                           # week's edition once per ISO week (an empty
                                           # build counts)
    python scripts/run_weekly.py collect   # collect and summarize only
    python scripts/run_weekly.py build     # (re)build this week's edition from stored items
    python scripts/run_weekly.py all       # collect, then (re)build

Collecting daily matters because busy feeds only list their latest posts: a
weekly fetch of the Google Blog saw about 1.4 days of a 7-day week. Building
from "auto" means a missed or failed Monday run is made up by the next run.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml
from dateutil import parser as dateparser

if __package__ in (None, ""):
    # Allow running as `python scripts/run_weekly.py` by fixing sys.path/package.
    sys.path.append(str(Path(__file__).resolve().parents[1]))
    __package__ = "scripts"

from .analyze import analyze, assign_tiers, bucket_item
from .build_digest import build_digest, iso_week_path
from .collect import collect_all
from .fetch_text import fetch_article_text
from .health import update_health
from .store import load_items, load_pipeline, load_sources, save_items, save_pipeline, save_sources
from .summarize_openai import summarize_item, write_brief

# A post we have never seen is only new if it is recent. This stops a newly
# added or moved feed from pulling its whole back catalogue into one edition.
MAX_AGE_DAYS = 14


def parse_time(value: str) -> datetime | None:
    try:
        parsed = dateparser.parse(value)
    except (ValueError, OverflowError, TypeError):
        return None
    if parsed and parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def is_recent(item: dict[str, Any], now: datetime) -> bool:
    published = parse_time(item.get("published") or "")
    return published is None or published >= now - timedelta(days=MAX_AGE_DAYS)


def select_new(raw: list[dict[str, Any]], known: set[str], now: datetime) -> list[dict[str, Any]]:
    """Unseen, recent items, each id once."""
    out, seen = [], set(known)
    for it in raw:
        if it["id"] in seen or not is_recent(it, now):
            continue
        seen.add(it["id"])
        out.append(it)
    return out


def collect(cfg: dict[str, Any], items: dict[str, dict[str, Any]], now: datetime) -> int:
    """Collect and summarize new items into `items`. Returns how many were added."""
    stamp = now.isoformat()
    raw, reports = collect_all(cfg)
    configured = {r["name"] for r in reports}
    save_sources(update_health(load_sources(), reports, stamp, configured))
    for rep in reports:
        state = f"{rep['count']} items" if rep["ok"] else f"FAILED: {rep['error']}"
        print(f"  {rep['name']}: {state}")

    new_items = select_new(raw, set(items), now)
    print(f"{len(new_items)} new items to summarize.")
    if new_items and not os.getenv("OPENAI_API_KEY", "").strip():
        raise RuntimeError("OPENAI_API_KEY is not set; new items cannot be summarized.")
    added = failed = 0
    try:
        for it in new_items:
            text = fetch_article_text(it["url"])[0] if it.get("kind") == "article" else ""
            try:
                data = summarize_item(title=it.get("title", ""), url=it["url"], kind=it.get("kind", "article"),
                                      published=it.get("published", ""), text=text)
            except Exception as exc:  # leave it unstored so the next run retries it
                failed += 1
                print(f"::warning title=Summary failed::{it['url']}: {type(exc).__name__}: {exc}"[:500])
                continue
            items[it["id"]] = {
                **it,
                "first_seen": stamp,
                "bucket": bucket_item(it.get("title", ""), it["url"]),
                "relevance": data["relevance"],
                "summary": data.get("summary", ""),
                "why_it_matters": data.get("why_it_matters", ""),
                "actions": data.get("actions", []),
                "edition": None,
            }
            added += 1
    finally:
        save_items(items)  # keep what was summarized even if a later item crashes the run
    if failed and not added:
        raise RuntimeError(f"All {failed} summaries failed; see the warnings above.")
    if any(rep["ok"] for rep in reports):  # the last run that read at least one source; This week shows it
        save_pipeline({**load_pipeline(), "last_collect": stamp})
    return added


def build(items: dict[str, dict[str, Any]]) -> Path | None:
    """Select this week's candidates, write its edition, and save which items went into it.

    Candidates are the items not yet in an edition that were collected before this
    Monday (00:00 UTC), older backlog included, plus the items already assigned to
    this week, so a rebuild keeps them and adds any earlier item it missed. Items
    collected on Monday itself, including by the run that builds, wait for the next
    edition. assign_tiers ranks the candidates and decides which are published.
    """
    path = iso_week_path()  # once: the clock may pass Monday while the brief is written
    edition = path.stem
    cutoff = date.fromisocalendar(int(edition[:4]), int(edition[-2:]), 1).isoformat()
    selected = [it for it in items.values() if it.get("edition") == edition
                or (it.get("edition") is None and (it.get("first_seen") or "")[:10] < cutoff)]
    if not selected:
        print(f"No items for {edition}.")
        mark_built(edition)
        return None
    for it in selected:
        it["edition"] = edition
    analysis = analyze(selected)
    published = assign_tiers(analysis["items"])
    brief = brief_for(published)
    # Edition file and digest/README.md first, then the assignments, then the mark: a
    # build that fails at any step leaves the week unmarked, so the next auto run redoes
    # all of it, and no story is assigned to an edition that was never written.
    build_digest(analysis["items"], analysis["buckets"], brief, path, published)
    save_items(items)
    mark_built(edition)
    print(f"Digest updated: {path.as_posix()} ({len(selected)} items selected, {len(published)} published)")
    return path


BRIEF_STORIES = 12


def brief_for(published: list[dict[str, Any]]) -> list[str] | None:
    """The 60-second brief, written from the edition's top stories (`published` is the
    ranked list from assign_tiers). None if it fails: an edition without a brief is
    better than no edition."""
    top = [it for it in published if it["tier"] in ("must", "worth")][:BRIEF_STORIES]
    # A week of only releases or low-rated stories still gets a brief, from its best stories.
    top = top or published[:BRIEF_STORIES]
    if not top:
        return None
    shipped = sum(1 for it in published if it["tier"] == "shipped" and not any(it is t for t in top))
    try:
        return write_brief(top, shipped)
    except Exception as exc:
        print(f"::warning title=Brief failed::{type(exc).__name__}: {exc}"[:500])
        return None


def mark_built(edition: str) -> None:
    """Record a finished build, even an empty one, so a quiet Monday does not turn
    Tuesday's few items into the edition. This is the last step of a build: a build
    that fails before it is retried by the next auto run."""
    save_pipeline({**load_pipeline(), "last_build_week": edition})


def needs_build() -> bool:
    """True until a build of this ISO week finishes (mark_built). The edition file
    alone does not count: a build can write it and then fail."""
    return load_pipeline().get("last_build_week") != iso_week_path().stem


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", nargs="?", choices=("auto", "collect", "build", "all"), default="auto")
    mode = ap.parse_args(argv).mode

    items = load_items()
    try:
        if mode != "build":
            cfg = yaml.safe_load(Path("sources.yaml").read_text(encoding="utf-8"))
            collect(cfg, items, datetime.now(timezone.utc))
    finally:
        # Build even if collecting failed: the week's items were already summarized on earlier days.
        if mode in ("build", "all") or (mode == "auto" and needs_build()):
            build(items)


if __name__ == "__main__":
    main()
