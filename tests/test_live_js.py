"""web/live.js run against This week pages built by build_site, with a fixed clock and
localStorage kept between visits (see tests/live_dom.js). Skipped without Node, except
in CI, where a missing node fails instead of silently skipping."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.append(str(Path(__file__).resolve().parents[1]))

from scripts.build_site import build_site

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
BUILT = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)  # a Thursday
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class Tree(HTMLParser):
    """The page as {"tag", "attrs", "children"} nodes, text as strings."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = {"tag": "#document", "attrs": {}, "children": []}
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = {"tag": tag, "attrs": {k: v or "" for k, v in attrs}, "children": []}
        self.stack[-1]["children"].append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1]["children"].append({"tag": tag, "attrs": {k: v or "" for k, v in attrs}, "children": []})

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i]["tag"] == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        self.stack[-1]["children"].append(data)


def story(n, seen):
    return {"id": f"i{n}", "title": f"Story {n}", "url": f"https://example.com/{n}", "kind": "article",
            "bucket": "security", "relevance": 3, "summary": f"Summary {n}", "first_seen": seen, "edition": None}


MON, TUE, WED, THU = (f"2026-12-{d}T06:00:00+00:00" for d in (14, 15, 16, 17))


class LiveScriptTest(unittest.TestCase):
    def setUp(self):
        if not NODE:
            if os.getenv("CI"):
                self.fail("node is not on the PATH; tests/test_live_js.py needs it")
            self.skipTest("node is not installed")

    def page(self, items, collected=WED):
        """This week's page for `items`, built at BUILT, as a tree."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "digest/2026").mkdir(parents=True)
            (root / "digest/2026/2026-W50.md").write_text("## SECURITY\n### [Old](https://example.org/old)\n")
            (root / "web").mkdir()
            (root / "web/style.css").write_text("body {}")
            (root / "items.jsonl").write_text("".join(json.dumps(i) + "\n" for i in items))
            (root / "pipeline.json").write_text(json.dumps({"last_collect": collected}))
            build_site(root / "digest", root / "web", root / "_site", root / "items.jsonl", BUILT,
                       root / "pipeline.json")
            tree = Tree()
            tree.feed((root / "_site/live.html").read_text(encoding="utf-8"))
        return tree.root

    def visit(self, page, now, storage, tz="UTC"):
        """Run live.js on `page` at `now` for a reader in `tz`; storage None means
        localStorage is blocked. The locale is fixed: live.js formats dates with it."""
        run = subprocess.run(
            [NODE, str(ROOT / "tests/live_dom.js")], capture_output=True, text=True,
            input=json.dumps({"script": str(ROOT / "web/live.js"), "page": page, "now": now, "storage": storage}),
            env={**os.environ, "TZ": tz, "LC_ALL": "en_US.UTF-8", "LANG": "en_US.UTF-8"})
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_return_visits_mark_only_stories_collected_since_the_last_build_seen(self):
        first = self.page([story(1, MON), story(2, TUE)])
        seen = self.visit(first, "2026-12-17T10:00:00Z", {})
        self.assertEqual(seen["new"], [])
        self.assertEqual(seen["status"], "Stories that arrive after this visit will be marked New next time.")
        again = self.visit(first, "2026-12-17T11:00:00Z", seen["storage"])  # reload, same build
        self.assertEqual(again["new"], [])
        self.assertEqual(again["status"], seen["status"])

        second = self.page([story(1, MON), story(2, TUE), story(3, WED)])
        later = self.visit(second, "2026-12-17T12:00:00Z", again["storage"])
        self.assertEqual(later["new"], [WED])
        self.assertEqual(later["status"], "1 story is new since your last visit.")
        self.assertEqual(later["new_titles"], ["New: Story 3"])
        reload = self.visit(second, "2026-12-17T13:00:00Z", later["storage"])  # same build keeps the markers
        self.assertEqual(reload["new"], [WED])

        third = self.page([story(1, MON), story(2, TUE), story(3, WED), story(4, THU), story(5, THU)])
        self.assertEqual(self.visit(third, "2026-12-17T14:00:00Z", reload["storage"])["status"],
                         "2 stories are new since your last visit.")

    def test_every_story_is_new_after_a_visit_that_found_none(self):
        empty = self.visit(self.page([]), "2026-12-14T10:00:00Z", {})
        self.assertEqual(empty["storage"], {"agentWeekly:thisWeek": '{"built":"empty","previous":null}'})
        filled = self.visit(self.page([story(1, MON), story(2, TUE)]), "2026-12-17T10:00:00Z", empty["storage"])
        self.assertEqual(sorted(filled["new"]), [MON, TUE])

    def test_blocked_storage_marks_nothing_but_still_relabels_dates(self):
        seen = self.visit(self.page([story(1, MON), story(2, TUE)]), "2026-12-16T10:00:00Z", None)
        self.assertEqual(seen["new"], [])
        self.assertEqual(seen["status"], "Stories that arrive after your visit are marked New.")
        self.assertEqual(seen["today"], ["2026-12-16"])
        self.assertEqual(seen["day_count"], "Day 3 of 7")
        self.assertEqual(seen["day_labels"], ["Yesterday", "Monday, December 14"])

    def test_dates_follow_the_reader_and_old_collections_are_flagged(self):
        page = self.page([story(1, MON)], collected=WED)
        fresh = self.visit(page, "2026-12-17T10:00:00Z", {})
        self.assertEqual(fresh["updated_class"], "")
        self.assertTrue(fresh["updated"].startswith("Last collected Wednesday"), fresh["updated"])
        self.assertNotIn("missing", fresh["updated"])

        stale = self.visit(page, "2026-12-17T18:01:00Z", {})  # 36 hours and a minute later
        self.assertEqual(stale["updated_class"], "stale")
        self.assertIn("Newer stories may be missing.", stale["updated"])
        self.assertEqual(stale["today"], ["2026-12-17"])

        # 05:00 UTC on the 16th is still the 15th in Los Angeles.
        west = self.visit(self.page([story(1, MON), story(2, TUE)]), "2026-12-16T05:00:00Z", {},
                          tz="America/Los_Angeles")
        self.assertEqual(west["today"], ["2026-12-15"])
        self.assertEqual(west["day_count"], "Day 2 of 7")
        self.assertEqual(west["day_labels"], ["Today", "Yesterday"])

        next_week = self.visit(page, "2026-12-22T10:00:00Z", {})  # page left open into the next week
        self.assertEqual(next_week["today"], [])
        self.assertEqual(next_week["day_count"], "hidden")


if __name__ == "__main__":
    unittest.main()
