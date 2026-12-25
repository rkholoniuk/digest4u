"""Daily collect / weekly build pipeline. Needs requirements.txt installed (skipped otherwise)."""
from datetime import datetime, timedelta, timezone
import importlib.util
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

DEPS = all(importlib.util.find_spec(m) for m in ("feedparser", "requests", "yaml", "dateutil", "openai"))

if DEPS:
    import requests

    from scripts import collect as collect_mod
    from scripts import run_weekly
    from scripts.analyze import score_item
    from scripts.build_site import parse_stories
    from scripts.health import FAIL_AFTER, broken, update_health
    from scripts.store import load_items, load_pipeline, save_items
    from scripts.summarize_openai import parse_relevance

NOW = datetime(2026, 12, 15, 6, 0, tzinfo=timezone.utc)
WEEK = Path("digest/2026/2026-W52.md")  # published Monday Dec 21: holds Dec 14–20, so NOW


def raw(n, days_old=1, **extra):
    return {"id": f"id{n}", "url": f"https://example.com/{n}", "title": f"Post {n}", "kind": "article",
            "source": "https://example.com/feed", "published": (NOW - timedelta(days=days_old)).isoformat(), **extra}


SUMMARY = {"summary": "S", "why_it_matters": "W", "actions": ["A"], "relevance": 2}


@unittest.skipUnless(DEPS, "pipeline dependencies not installed")
class PipelineTest(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self._cwd = os.getcwd()
        os.chdir(self._tmp.name)
        # No test may reach OpenAI, even when the developer has OPENAI_API_KEY set.
        client = patch("scripts.summarize_openai.OpenAI")
        self.addCleanup(lambda: self.assertFalse(client_mock.called, "a test called the OpenAI client"))
        client_mock = client.start()
        self.addCleanup(client.stop)
        # Builds get no brief by default; the brief tests patch write_brief themselves.
        brief = patch.object(run_weekly, "write_brief", return_value=[])
        brief.start()
        self.addCleanup(brief.stop)

    def tearDown(self):
        os.chdir(self._cwd)
        self._tmp.cleanup()

    def test_select_new_skips_known_duplicate_and_old_items(self):
        undated = raw(5)
        undated["published"] = ""
        items = [raw(1), raw(1), raw(2), raw(3, days_old=30), raw(4, days_old=13), undated]
        chosen = run_weekly.select_new(items, {"id2"}, NOW)
        self.assertEqual([it["id"] for it in chosen], ["id1", "id4", "id5"])

    def test_health_counts_streaks_and_forgets_removed_sources(self):
        prev = {"Gone": {"consecutive_failures": 9}, "Feed": {"consecutive_failures": FAIL_AFTER - 1}}
        bad = [{"name": "Feed", "ok": False, "count": 0, "error": "HTTP 410"}]
        health = update_health(prev, bad, "t1", {"Feed"})
        self.assertNotIn("Gone", health)
        self.assertEqual(health["Feed"]["consecutive_failures"], FAIL_AFTER)
        self.assertEqual(broken(health), ["Feed"])
        good = [{"name": "Feed", "ok": True, "count": 4, "error": ""}]
        health = update_health(health, good, "t2", {"Feed"})
        self.assertEqual((health["Feed"]["consecutive_failures"], health["Feed"]["last_ok"]), (0, "t2"))
        self.assertEqual(broken(health), [])

    def test_html_answer_and_http_errors_fail_only_their_source(self):
        html = MagicMock(status_code=200, content=b"<html><body>Moved</body></html>",
                         headers={"content-type": "text/html"})
        gone = MagicMock()
        gone.raise_for_status.side_effect = requests.HTTPError(response=MagicMock(status_code=410))
        feed = MagicMock(status_code=200, headers={}, content=b"""<?xml version="1.0"?><rss version="2.0">
            <channel><title>t</title><item><title>Hi</title><link>https://example.com/a</link>
            <pubDate>Mon, 14 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>""")
        cfg = {"rss": [{"name": n, "type": "rss", "url": f"https://x/{n}"} for n in ("html", "gone", "ok")]}
        with patch.object(collect_mod.requests, "get", side_effect=[html, gone, feed]):
            items, reports = collect_mod.collect_all(cfg)
        self.assertEqual([(r["name"], r["ok"]) for r in reports], [("html", False), ("gone", False), ("ok", True)])
        self.assertIn("no feed entries", reports[0]["error"])
        self.assertEqual(reports[1]["error"], "HTTP 410")
        self.assertEqual([(i["url"], i["published"]) for i in items],
                         [("https://example.com/a", "2026-12-14T10:00:00+00:00")])

    def run_collect(self, found, summarize=None, store=None, reports=None, now=NOW):
        store = {} if store is None else store
        reports = reports or [{"name": "Feed", "ok": True, "count": len(found), "error": ""}]
        with patch.object(run_weekly, "collect_all", return_value=(found, reports)), \
             patch.object(run_weekly, "fetch_article_text", return_value=("text", "h")), \
             patch.object(run_weekly, "summarize_item", side_effect=summarize or (lambda **kw: dict(SUMMARY))), \
             patch.dict(os.environ, {"OPENAI_API_KEY": "test"}):
            added = run_weekly.collect({"rss": []}, store, now)
        return added, store

    def test_collect_stores_summaries_without_article_text_and_retries_failures(self):
        def summarize(**kw):
            if kw["url"].endswith("/2"):
                raise TimeoutError("slow")
            return dict(SUMMARY)

        added, _ = self.run_collect([raw(1), raw(2)], summarize)
        self.assertEqual(added, 1)
        stored = load_items()
        self.assertEqual(list(stored), ["id1"])  # id2 is retried tomorrow
        item = stored["id1"]
        self.assertEqual((item["edition"], item["relevance"], item["first_seen"]), (None, 2, NOW.isoformat()))
        self.assertNotIn("content_text", item)
        self.assertTrue(Path("data/sources.json").exists())

    def test_collect_records_when_it_last_succeeded(self):
        self.run_collect([])  # nothing new is still a successful collection
        self.assertEqual(load_pipeline()["last_collect"], NOW.isoformat())

    def test_collect_records_a_collection_only_when_a_source_answered(self):
        self.run_collect([])
        failed = [{"name": n, "ok": False, "count": 0, "error": "HTTP 503"} for n in ("Feed", "Repo")]
        self.run_collect([], reports=failed, now=NOW + timedelta(days=2))
        self.assertEqual(load_pipeline()["last_collect"], NOW.isoformat())
        one_ok = [failed[0], {"name": "Repo", "ok": True, "count": 0, "error": ""}]
        self.run_collect([], reports=one_ok, now=NOW + timedelta(days=3))
        self.assertEqual(load_pipeline()["last_collect"], (NOW + timedelta(days=3)).isoformat())

    def test_collect_fails_when_every_summary_fails_or_key_is_missing(self):
        with self.assertRaises(RuntimeError):
            self.run_collect([raw(1)], lambda **kw: (_ for _ in ()).throw(ValueError("bad json")))
        self.assertNotIn("last_collect", load_pipeline())
        reports = [{"name": "Feed", "ok": True, "count": 1, "error": ""}]
        with patch.object(run_weekly, "collect_all", return_value=([raw(1)], reports)), \
             patch.dict(os.environ, {"OPENAI_API_KEY": ""}), self.assertRaises(RuntimeError):
            run_weekly.collect({"rss": []}, {}, NOW)

    def test_build_takes_unassigned_items_and_rebuilds_the_same_week(self):
        _, store = self.run_collect([raw(1), raw(2)])
        store["old"] = dict(store["id1"], id="old", url="https://example.com/old", edition="2026-W50")
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK), \
             patch("scripts.build_digest.iso_week_path", return_value=WEEK):
            run_weekly.build(store)
            self.assertEqual({k: v["edition"] for k, v in load_items().items()},
                             {"id1": "2026-W52", "id2": "2026-W52", "old": "2026-W50"})
            self.run_collect([raw(3)], store=store)
            run_weekly.build(store)
        text = WEEK.read_text(encoding="utf-8")
        self.assertEqual(text.count("### ["), 3)
        self.assertNotIn("/old>)", text)

    def test_build_leaves_items_from_monday_itself_for_the_next_edition(self):
        _, store = self.run_collect([raw(1)])
        # W52 is published Monday, December 21: its cutoff is 00:00 UTC that day.
        for key, seen in (("sun", "2026-12-20T23:59:59+00:00"), ("mon", "2026-12-21T00:00:00+00:00")):
            store[key] = dict(store["id1"], id=key, url=f"https://example.com/{key}", first_seen=seen)
        following = Path("digest/2026/2026-W53.md")
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK):
            run_weekly.build(store)
        self.assertEqual({k: v["edition"] for k, v in load_items().items()},
                         {"id1": "2026-W52", "sun": "2026-W52", "mon": None})
        with patch.object(run_weekly, "iso_week_path", return_value=following):
            run_weekly.build(store)
        self.assertEqual({k: v["edition"] for k, v in load_items().items()},
                         {"id1": "2026-W52", "sun": "2026-W52", "mon": "2026-W53"})
        this_week, next_week = WEEK.read_text(encoding="utf-8"), following.read_text(encoding="utf-8")
        self.assertIn("/sun>)", this_week)
        self.assertNotIn("/mon>)", this_week)
        self.assertIn("/mon>)", next_week)
        self.assertEqual(next_week.count("### ["), 1)

    def test_build_writes_the_brief_and_survives_its_failure(self):
        _, store = self.run_collect([raw(1), raw(2)])
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK), \
             patch("scripts.build_digest.iso_week_path", return_value=WEEK), \
             patch.object(run_weekly, "write_brief", return_value=["Point A", "Point B"]) as brief:
            run_weekly.build(store)
        self.assertEqual(len(brief.call_args.args[0]), 2)  # the edition's top stories
        self.assertIn("## Brief\n\n- Point A\n- Point B", WEEK.read_text(encoding="utf-8"))
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK), \
             patch("scripts.build_digest.iso_week_path", return_value=WEEK), \
             patch.object(run_weekly, "write_brief", side_effect=TimeoutError("slow")):
            run_weekly.build(store)
        text = WEEK.read_text(encoding="utf-8")
        self.assertNotIn("## Brief", text)
        self.assertEqual(text.count("### ["), 2)

    def test_build_writes_the_week_it_selected_even_if_the_clock_moves_on(self):
        _, store = self.run_collect([raw(1)])
        later = Path("digest/2026/2026-W53.md")  # the clock crossed Monday during the brief request
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK), \
             patch("scripts.build_digest.iso_week_path", return_value=later):
            self.assertEqual(run_weekly.build(store), WEEK)
        self.assertTrue(WEEK.exists())
        self.assertFalse(later.exists())
        self.assertEqual(load_items()["id1"]["edition"], "2026-W52")

    def test_build_ranks_the_edition_once(self):
        from scripts import analyze, build_digest
        _, store = self.run_collect([raw(1), raw(2)])
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK), \
             patch.object(run_weekly, "assign_tiers", wraps=analyze.assign_tiers) as here, \
             patch.object(build_digest, "assign_tiers", wraps=analyze.assign_tiers) as there:
            run_weekly.build(store)
        self.assertEqual(here.call_count + there.call_count, 1)
        self.assertEqual(WEEK.read_text(encoding="utf-8").count("### ["), 2)

    def stored(self, n, relevance, title, hour, kind="article"):
        return {"id": f"s{n}", "url": f"https://example.com/s{n}", "title": title, "kind": kind,
                "relevance": relevance, "summary": f"S{n}", "edition": None,
                "first_seen": f"2026-12-1{4 + hour // 24}T{hour % 24:02d}:00:00+00:00"}

    def build_with_brief(self, store):
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK), \
             patch.object(run_weekly, "write_brief", return_value=["A", "B", "C"]) as brief:
            run_weekly.build(store)
        return brief

    def test_brief_gets_the_top_ranked_stories_in_order_and_the_shipped_count(self):
        store = {}
        for n in range(4):  # relevance 3: three Must read, then the best Worth reading
            store[f"s{n}"] = self.stored(n, 3, f"Security m{n}", hour=n)
        for n in range(10, 22):  # relevance 2 in two topics, newest ranks first
            store[f"s{n}"] = self.stored(n, 2, f"{'Payments' if n % 2 else 'Trading'} w{n}", hour=n)
        store["s30"] = self.stored(30, 1, "Security low", hour=30)  # In brief
        store["s31"] = self.stored(31, 3, "Release v1", hour=31, kind="release")  # Shipped
        store["s32"] = self.stored(32, 3, "Commit x", hour=32, kind="commit")
        stories, shipped = self.build_with_brief(store).call_args.args
        self.assertEqual([it["id"] for it in stories],
                         ["s3", "s2", "s1", "s0"] + [f"s{n}" for n in range(21, 13, -1)])  # 12 at most
        self.assertEqual(shipped, 2)

    def test_brief_uses_the_best_published_stories_when_nothing_is_relevant(self):
        store = {"s1": self.stored(1, 3, "Release v1", hour=1, kind="release"),
                 "s2": self.stored(2, 3, "Release v2", hour=2, kind="release"),
                 "s3": self.stored(3, 0, "Unrelated", hour=3)}
        stories, shipped = self.build_with_brief(store).call_args.args
        self.assertEqual([it["id"] for it in stories], ["s2", "s1", "s3"])
        self.assertEqual(shipped, 0)  # the releases are among the stories already
        self.assertIn("## Brief\n\n- A\n- B\n- C", WEEK.read_text(encoding="utf-8"))

    def test_build_publishes_a_stored_item_without_a_url(self):
        _, store = self.run_collect([raw(1)])
        del store["id1"]["url"]
        save_items(store)  # stores the missing URL as null
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK):
            self.assertEqual(run_weekly.build(load_items()), WEEK)
        self.assertEqual([(s.title, s.url) for s in parse_stories(WEEK)], [("Post 1", "")])

    def test_build_without_items_writes_nothing(self):
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK):
            self.assertIsNone(run_weekly.build({"x": {"id": "x", "edition": "2026-W50"}}))
        self.assertFalse(WEEK.exists())

    def run_main(self, mode, collect_effect=None):
        """Run main() with collect/build stubbed; return the stages called, in order."""
        calls = []

        def fake_collect(*args):
            calls.append("collect")
            if collect_effect:
                collect_effect()

        Path("sources.yaml").write_text("rss: []\n", encoding="utf-8")
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK), \
             patch.object(run_weekly, "collect", side_effect=fake_collect), \
             patch.object(run_weekly, "build", side_effect=lambda items: calls.append("build")):
            try:
                run_weekly.main([mode] if mode else [])
            except RuntimeError as exc:
                calls.append(f"raised: {exc}")
        return calls

    def test_auto_builds_until_the_week_is_marked_built(self):
        self.assertEqual(self.run_main(None), ["collect", "build"])
        WEEK.parent.mkdir(parents=True)
        WEEK.write_text("# written, then the build failed\n", encoding="utf-8")
        self.assertEqual(self.run_main("auto"), ["collect", "build"])  # the file alone does not count
        run_weekly.mark_built(WEEK.stem)
        self.assertEqual(self.run_main("auto"), ["collect"])
        self.assertEqual(self.run_main("all"), ["collect", "build"])
        self.assertEqual(self.run_main("collect"), ["collect"])
        self.assertEqual(self.run_main("build"), ["build"])

    def test_auto_tries_the_build_once_per_week_even_when_it_was_empty(self):
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK):
            self.assertTrue(run_weekly.needs_build())
            self.assertIsNone(run_weekly.build({}))  # quiet Monday: nothing to publish
            self.assertFalse(run_weekly.needs_build())  # Tuesday's items wait for next week
        self.assertFalse(WEEK.exists())

    def test_auto_retries_a_build_that_failed_to_save_its_items(self):
        _, store = self.run_collect([raw(1)])
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK), \
             patch.object(run_weekly, "save_items", side_effect=OSError("disk full")), \
             self.assertRaises(OSError):
            run_weekly.build(store)
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK):
            self.assertTrue(run_weekly.needs_build())  # the next run builds the week again

    def test_a_failed_edition_write_assigns_no_story_and_is_retried(self):
        _, store = self.run_collect([raw(1)])
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK), \
             patch.object(run_weekly, "build_digest", side_effect=OSError("disk full")), \
             self.assertRaises(OSError):
            run_weekly.build(store)
        self.assertIsNone(load_items()["id1"]["edition"])  # still on This week, still a candidate
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK):
            self.assertTrue(run_weekly.needs_build())
            self.assertEqual(run_weekly.build(load_items()), WEEK)
            self.assertFalse(run_weekly.needs_build())
        self.assertEqual(load_items()["id1"]["edition"], "2026-W52")

    def test_a_failed_readme_update_after_the_edition_is_retried(self):
        _, store = self.run_collect([raw(1)])
        Path("digest/README.md").mkdir(parents=True)  # writing it fails
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK), self.assertRaises(OSError):
            run_weekly.build(store)
        self.assertTrue(WEEK.exists())
        self.assertIsNone(load_items()["id1"]["edition"])
        Path("digest/README.md").rmdir()
        with patch.object(run_weekly, "iso_week_path", return_value=WEEK):
            self.assertTrue(run_weekly.needs_build())  # the edition file exists, but the build did not finish
            self.assertEqual(run_weekly.build(load_items()), WEEK)
            self.assertFalse(run_weekly.needs_build())
        self.assertIn("2026-W52", Path("digest/README.md").read_text(encoding="utf-8"))
        self.assertEqual(load_items()["id1"]["edition"], "2026-W52")

    def test_build_still_runs_and_error_surfaces_when_collect_fails(self):
        def boom():
            raise RuntimeError("OpenAI down")
        self.assertEqual(self.run_main("auto", boom), ["collect", "build", "raised: OpenAI down"])

    def test_store_round_trip_is_stable(self):
        items = {"b": {"id": "b", "first_seen": "2", "actions": ["é"]}, "a": {"id": "a", "first_seen": "1"}}
        save_items(items)
        first = Path("data/items.jsonl").read_text(encoding="utf-8")
        self.assertEqual(first.splitlines()[0][:9], '{"id": "a')
        save_items(load_items())
        self.assertEqual(Path("data/items.jsonl").read_text(encoding="utf-8"), first)

    def test_brief_response_is_cleaned_and_validated(self):
        from scripts import summarize_openai as so
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test"}), \
             patch.object(so, "_ask", return_value='{"brief": ["  One\\n point ", "", "Two", "3", "4", "5", "6"]}'):
            self.assertEqual(so.write_brief([{"title": "T", "summary": "S"}]), ["One point", "Two", "3", "4", "5"])
        for answer in ('{"brief": "not a list"}', '{"brief": [null, {"title": "Story"}, "One", "Two"]}',
                       '{"brief": ["One", " ", "Two"]}'):
            with self.subTest(answer=answer), patch.dict(os.environ, {"OPENAI_API_KEY": "test"}), \
                 patch.object(so, "_ask", return_value=answer), self.assertRaises(ValueError):
                so.write_brief([{"title": "T", "summary": "S"}])
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test"}), \
             patch.object(so, "_ask", return_value='{"brief": [null, 7, "One", "Two", "Three"]}'):
            self.assertEqual(so.write_brief([{"title": "T", "summary": "S"}]), ["One", "Two", "Three"])

    def test_relevance_is_clamped_and_ranks_items(self):
        self.assertEqual([parse_relevance(v) for v in (5, -1, "2", None, "x")], [3, 0, 2, 1, 1])
        self.assertGreater(score_item("article", "other", "", 3), score_item("commit", "skills", "", 0))


if __name__ == "__main__":
    unittest.main()
