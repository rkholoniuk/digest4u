"""Importance tiers, the 60-second brief, This week, and the pages that show them (stdlib only)."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.analyze import MUST_READ, WORTH_PER_TOPIC, assign_tiers
from scripts.build_digest import build_digest
from scripts.store import load_items, save_items
from scripts.build_site import build_site, covered, first_sentence, parse_edition

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)  # a Thursday


def item(n, relevance=2, kind="article", bucket="security", score=None, **extra):
    return {"id": f"i{n}", "title": f"Story {n}", "url": f"https://example.com/{n}", "kind": kind,
            "bucket": bucket, "relevance": relevance, "score": n if score is None else score,
            "summary": f"Summary {n}", "first_seen": f"2026-12-1{n % 7}T06:00:00+00:00", **extra}


class TierTest(unittest.TestCase):
    def tiers(self, items):
        assign_tiers(items)
        return {it["id"]: it["tier"] for it in items}

    def test_rules(self):
        items = [item(9, 3), item(8, 2), item(7, 3), item(6, 2), item(5, 1), item(4, 0),
                 item(3, None), item(2, 3, kind="release"), item(1, 1, kind="commit")]
        tiers = self.tiers(items)
        self.assertEqual([k for k, v in tiers.items() if v == "must"], ["i9", "i8", "i7"][:MUST_READ])
        self.assertEqual(tiers["i6"], "worth")
        self.assertEqual((tiers["i5"], tiers["i4"]), ("brief", "brief"))
        self.assertEqual(tiers["i3"], "worth")  # migrated items have no rating
        self.assertEqual((tiers["i2"], tiers["i1"]), ("shipped", "shipped"))

    def test_relevance_outranks_score_and_ties_break_by_newest_collected(self):
        # i1 has the highest score but the lowest relevance, so it still ranks last.
        items = [item(1, 2, bucket="security", score=9.0, first_seen="2026-12-16T06:00:00+00:00"),
                 item(2, 3, bucket="other", score=4.0, first_seen="2026-12-15T06:00:00+00:00"),
                 item(3, 3, score=5.0, first_seen="2026-12-14T06:00:00+00:00", published="Wed, 16 Dec"),
                 item(4, 3, score=5.0, first_seen="2026-12-17T06:00:00+00:00", published="Fri, 18 Dec")]
        published = assign_tiers(items)
        self.assertEqual([it["id"] for it in published], ["i4", "i3", "i2", "i1"])
        self.assertEqual([it["rank"] for it in published], [1, 2, 3, 4])
        self.assertEqual(published[3]["tier"], "worth")  # relevance 2 loses to relevance 3

    def test_crowded_topic_spills_into_brief_and_then_drops(self):
        items = [item(100 - n, 2, score=100 - n) for n in range(MUST_READ + WORTH_PER_TOPIC + 12)]
        published = assign_tiers(items)
        counts = {t: sum(1 for it in published if it["tier"] == t) for t in ("must", "worth", "brief")}
        self.assertEqual(counts, {"must": MUST_READ, "worth": WORTH_PER_TOPIC, "brief": 10})
        self.assertEqual(sum(1 for it in items if it["tier"] is None), 2)


class DigestFormatTest(unittest.TestCase):
    def write(self, root, items, buckets):
        path = root / "digest/2026/2026-W51.md"
        with patch("scripts.build_digest.iso_week_path", return_value=path), \
             patch("scripts.build_digest.Path", side_effect=lambda p: root / p):
            build_digest(items, buckets)
        return path

    def test_line_separators_in_fields_keep_the_edition_readable(self):
        separators = "\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"
        story = dict(item(1, 3), title=f"Split{separators}title", summary="One\u2028two",
                     actions=["Act\rnow"])
        with TemporaryDirectory() as tmp:
            path = self.write(Path(tmp), [story], {"security": [story]})
            _, stories = parse_edition(path)
        self.assertEqual([(s.title, s.summary, s.actions) for s in stories],
                         [("Split title", "One two", ["Act now"])])

    def test_title_cannot_replace_the_story_link(self):
        title = "Fix [docs](https://evil.example/x) \\ <https://evil.example/y> `code`"
        story = dict(item(1, 3), title=title)
        with TemporaryDirectory() as tmp:
            path = self.write(Path(tmp), [story], {"security": [story]})
            heading = next(line for line in path.read_text().splitlines() if line.startswith("### "))
            _, stories = parse_edition(path)
        # Markdown renderers see one link, to the canonical URL: brackets, autolinks and code are escaped.
        unescaped = re.sub(r"\\.", "", heading)
        self.assertEqual((unescaped.count("["), unescaped.count("]("), unescaped.count("<"), unescaped.count("`")),
                         (1, 1, 1, 0))  # the one < opens the link destination
        self.assertTrue(heading.endswith("](<https://example.com/1>)"))
        self.assertEqual((stories[0].title, stories[0].url), (title, "https://example.com/1"))
        plain = dict(item(2, 3), title="Plain title (v2)")  # control: ordinary titles are unchanged
        with TemporaryDirectory() as tmp:
            path = self.write(Path(tmp), [plain], {"security": [plain]})
            self.assertIn("### [Plain title (v2)](<https://example.com/2>)", path.read_text())

    def test_titles_in_editions_from_the_earlier_writer_keep_their_backslashes(self):
        # The earlier writer did not escape titles, so a backslash there is part of the title.
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "2026-W50.md"
            path.write_text("# Weekly Agent Digest — 2026-W50\n\n## SECURITY\n\n"
                            "### [Escape \\[brackets\\] with \\\\ in C:\\`code`](https://example.org/a)\n")
            _, stories = parse_edition(path)
        self.assertEqual(stories[0].title, "Escape \\[brackets\\] with \\\\ in C:\\`code`")

    def test_line_separators_in_a_url_keep_the_heading_on_one_line(self):
        separators = "\n\r\x0b\x0c\x1c\x1d\x1e\x85  "
        story = dict(item(1, 3), url=f"https://example.com/a{separators}b")
        plain = dict(item(2, 3), url="https://example.com/a_(b)?q=1#x")  # control: unchanged
        with TemporaryDirectory() as tmp:
            path = self.write(Path(tmp), [story, plain], {"security": [story, plain]})
            _, stories = parse_edition(path)
        self.assertEqual({s.title: s.url for s in stories},
                         {"Story 1": "https://example.com/a%0A%0D%0B%0C%1C%1D%1E%C2%85%E2%80%A8%E2%80%A9b",
                          "Story 2": plain["url"]})

    def test_url_cannot_end_the_story_link_early(self):
        url = "https://example.com/a) [Sign in](https://evil.example/x) <b>\\"
        story = dict(item(1, 3), url=url)
        with TemporaryDirectory() as tmp:
            path = self.write(Path(tmp), [story], {"security": [story]})
            heading = next(line for line in path.read_text().splitlines() if line.startswith("### "))
            _, stories = parse_edition(path)
        # The whole URL is written as one angle-delimited destination, with <, > and backslashes escaped,
        # and parse_edition reads the original URL back.
        self.assertEqual(heading, "### [Story 1](<https://example.com/a) [Sign in](https://evil.example/x) "
                                  "\\<b\\>\\\\>)")
        self.assertEqual(stories[0].url, url)

    def test_stories_without_id_or_url_stay_in_their_own_topic(self):
        first = dict(item(1, 3), url="")
        second = dict(item(2, 2, bucket="skills"), url="")
        del first["id"], second["id"]
        with TemporaryDirectory() as tmp:
            path = self.write(Path(tmp), [first, second], {"security": [first], "skills": [second]})
            _, stories = parse_edition(path)
        self.assertEqual(sorted((s.topic, s.title) for s in stories),
                         [("Security", "Story 1"), ("Skills", "Story 2")])

    def test_copied_bucket_entries_are_published(self):
        items = [item(1, 3), item(2, 2, bucket="skills")]
        buckets = {"security": [dict(items[0])], "skills": [dict(items[1])]}  # equal copies, not the same objects
        with TemporaryDirectory() as tmp:
            path = self.write(Path(tmp), items, buckets)
            text = path.read_text()
            _, stories = parse_edition(path)
        self.assertIn("Included: 2", text)
        self.assertEqual(sorted(s.title for s in stories), ["Story 1", "Story 2"])


class SiteTest(unittest.TestCase):
    def build(self, root, items, brief, live_items=(), pipeline=None):
        digest, web = root / "digest", root / "web"
        web.mkdir()
        (web / "style.css").write_text("body {}")
        path = digest / "2026/2026-W51.md"
        with patch("scripts.build_digest.iso_week_path", return_value=path), \
             patch("scripts.build_digest.Path", side_effect=lambda p: root / p):
            build_digest(items, {"security": [i for i in items if i["kind"] == "article"],
                                 "skills": [i for i in items if i["kind"] != "article"]}, brief)
        old = digest / "2026/2026-W50.md"
        old.write_text("## SECURITY\n### [Old story](https://example.org/old)\n- **Summary:** Before tiers\n")
        data = root / "items.jsonl"
        data.write_text("".join(json.dumps(i) + "\n" for i in live_items))
        state = root / "pipeline.json"
        state.write_text(json.dumps(pipeline or {"last_collect": "2026-12-17T06:00:00+00:00"}))
        build_site(digest, web, root / "_site", data, NOW, state)
        return path, root / "_site"

    def test_edition_round_trip_and_pages(self):
        items = [item(9, 3, title="An <agent> & tools"), item(8, 2),
                 item(5, 0, first_seen="2026-12-13T23:59:00+00:00"),
                 item(2, 3, kind="release", url="https://github.com/acme/kit/releases/v2", title="v2.0"),
                 item(1, 1, kind="commit", url="javascript:alert(1)", title="evil")]
        live = [dict(item(4, 3, title="Fresh <b>"), edition=None),
                dict(item(3, 0, title="Minor"), edition=None),
                dict(item(6, 3, title="Already published"), edition="2026-W51")]
        with TemporaryDirectory() as tmp:
            path, site = self.build(Path(tmp), items, ["Point one & <two>", "Point two"], live)
            brief, stories = parse_edition(path)
            self.assertEqual(brief, ["Point one & <two>", "Point two"])
            self.assertEqual({s.title: s.tier for s in stories}["v2.0"], "shipped")
            self.assertEqual({s.title: s.kind for s in stories}["v2.0"], "release")

            index = (site / "index.html").read_text()
            self.assertEqual(index, (site / "2026-W51.html").read_text())
            for text in ("The week in <em>60 seconds</em>", "Point one &amp; &lt;two&gt;", 'id="must-read"',
                         'id="in-brief"', "Shipped</h2>", "acme/kit", "Release",
                         "An &lt;agent&gt; &amp; tools", 'href="live.html"',
                         "Next issue · Monday, December 21", "1 story collected",  # the Dec 13 item predates this week
                         "Issue of <time datetime=\"2026-12-14\">Monday, December 14, 2026</time>",
                         "Stories from December 7–13, 2026"):
                self.assertIn(text, index)
            self.assertNotIn("javascript:", index)
            self.assertNotIn("Published", index)  # the build date can be later than the issue date

            old = (site / "2026-W50.html").read_text()
            self.assertIn("Old story", old)
            # No collection dates in the edition: the page cannot know which days it covers.
            self.assertIn('<time datetime="2026-12-07">Week of December 7, 2026</time>', old)
            self.assertNotIn("Stories from", old)
            archive = (site / "archive.html").read_text()
            self.assertIn("<b>December 7–13, 2026</b><span>Issue of Monday, December 14, 2026</span>", archive)
            self.assertIn("<b>Week of December 7, 2026</b><span>Week 50, 2026</span>", archive)
            self.assertNotIn("60 seconds", old)
            self.assertNotIn("live-banner", old)  # only the homepage links to This week

            week = (site / "live.html").read_text()
            self.assertIn("Day 4 of 7", week)
            self.assertIn('id="day-2026-12-14"', week)  # absolute dates; live.js says "Today"
            self.assertIn('href="#day-2026-12-14"', week)
            self.assertIn('data-updated="2026-12-17T06:00:00+00:00">Last collected December 17, 06:00 UTC.', week)
            self.assertIn("Monday, December 21", week)
            self.assertIn("Fresh &lt;b&gt;", week)
            self.assertNotIn("Already published", week)
            self.assertIn('data-seen="2026-12-14T06:00:00+00:00"', week)
            self.assertIn('src="assets/live.js"', week)

    def test_lead_is_the_top_ranked_must_read_whatever_its_topic(self):
        items = [item(1, 2, bucket="skills"), item(2, 3, bucket="security", score=1), item(3, 3, bucket="research")]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            digest, web = root / "digest", root / "web"
            web.mkdir()
            (web / "style.css").write_text("")
            path = digest / "2026/2026-W51.md"
            with patch("scripts.build_digest.iso_week_path", return_value=path), \
                 patch("scripts.build_digest.Path", side_effect=lambda p: root / p):
                build_digest(items, {"skills": [items[0]], "security": [items[1]], "research": [items[2]]})
            build_site(digest, web, root / "_site", None, NOW)
            html = (root / "_site/index.html").read_text()
        lead = html[html.index('class="lead"'):]
        self.assertLess(lead.index("Story 3"), lead.index("Story 2"))  # 3 has the higher score
        self.assertLess(lead.index("Story 2"), lead.index("Story 1"))  # 1 has lower relevance
        self.assertIn(">Story 3</a></h3>", lead)  # the headline links to the source

    def test_top_story_is_the_best_ranked_when_nothing_is_rated(self):
        items = [item(1, None, bucket="skills", score=1), item(2, None, bucket="security", score=3)]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "web").mkdir()
            (root / "web/style.css").write_text("")
            path = root / "digest/2026/2026-W51.md"
            with patch("scripts.build_digest.iso_week_path", return_value=path), \
                 patch("scripts.build_digest.Path", side_effect=lambda p: root / p):
                build_digest(items, {"skills": [items[0]], "security": [items[1]]})
            build_site(root / "digest", root / "web", root / "_site", None, NOW)
            html = (root / "_site/index.html").read_text()
        self.assertIn("Top story", html)
        self.assertIn(">Story 2</a></h3>", html[html.index('class="lead"'):html.index("</article>")])

    def test_worth_reading_is_compact_and_single_topics_share_a_section(self):
        # Three must-reads fill Must read; the rest are worth reading.
        items = [item(n, 3, bucket="security", score=100 + n, why_it_matters="Why") for n in (1, 2, 3)]
        items += [dict(item(4, 2, bucket="security"), summary="The first point is long enough to stand alone. Second point."),
                  item(5, 2, bucket="security"), item(6, 2, bucket="skills")]
        items += [item(7, 2, kind="release", bucket="skills", url="https://github.com/acme/kit/releases/v2")]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "web").mkdir()
            (root / "web/style.css").write_text("")
            path = root / "digest/2026/2026-W51.md"
            buckets = {"security": [i for i in items if i["bucket"] == "security"],
                       "skills": [i for i in items if i["bucket"] == "skills"]}
            with patch("scripts.build_digest.iso_week_path", return_value=path), \
                 patch("scripts.build_digest.Path", side_effect=lambda p: root / p):
                build_digest(items, buckets)
            build_site(root / "digest", root / "web", root / "_site", None, NOW)
            html = (root / "_site/index.html").read_text()
        security = html[html.index('id="topic-0"'):html.index('id="worth-reading"')]
        self.assertIn('<ul class="compact" role="list">', security)
        self.assertIn("<p>The first point is long enough to stand alone.</p>", security)  # one sentence, no card
        self.assertNotIn("<details>", security)
        self.assertIn("Also worth reading", html)  # Skills has one story
        self.assertIn(">Story 6</a></h3>", html[html.index('id="worth-reading"'):])
        self.assertIn('Also worth reading <small>1<span class="visually-hidden"> story</span></small>', html)
        self.assertIn('<span class="sub">Release · Dec 10</span>', html)  # shown on phones instead of 2 columns
        self.assertIn('aria-labelledby="shipped-title"', html)
        self.assertIn('Why it matters<span class="visually-hidden">: Story 3</span>', html)

    def test_issue_dates_name_the_week_the_stories_come_from(self):
        self.assertEqual(covered("2026-W51"), "December 7–13, 2026")
        self.assertEqual(covered("2026-W49"), "November 23–29, 2026")
        self.assertEqual(covered("2026-W50"), "November 30 – December 6, 2026")
        self.assertEqual(covered("2027-W01"), "December 28, 2026 – January 3, 2027")
        self.assertEqual(first_sentence("Version 2.0 adds hooks for every agent tool. It also fixes X."),
                         "Version 2.0 adds hooks for every agent tool.")
        for text in ("The U.S. Senate passed the agent safety bill this week. More later.",
                     "Anthropic Inc. Released a new model for agents and tools today. More later."):
            self.assertEqual(first_sentence(text), text.removesuffix(" More later."))
        self.assertEqual(first_sentence("Model 2 is out. It supports offline use."), "Model 2 is out.")
        self.assertEqual(first_sentence("Short one? Another."), "Short one?")
        self.assertEqual(first_sentence("J. Smith ships v1.5 today. More later."), "J. Smith ships v1.5 today.")
        self.assertEqual(first_sentence("No full stop"), "No full stop")

    def test_first_sentence_ends_before_a_number_and_after_an_exclamation(self):
        self.assertEqual(first_sentence("It shipped. 20 teams upgraded."), "It shipped.")
        self.assertEqual(first_sentence("The patch shipped! iOS users get the update today."), "The patch shipped!")
        self.assertEqual(first_sentence("Is it ready? npm says yes."), "Is it ready?")
        # Abbreviations before a number, and a full stop before a lowercase word, do not end it.
        for text in ("Costs fell approx. 20 percent this year.", "See Fig. 3 for the setup.",
                     "It ships with vol. 2 of the guide.", "It works with e.g. npm and pip."):
            self.assertEqual(first_sentence(text), text)

    def test_first_sentence_ends_after_a_closing_quote_and_not_after_a_month(self):
        self.assertEqual(first_sentence("“It shipped.” Teams can upgrade."), "“It shipped.”")
        self.assertEqual(first_sentence('He said "done." Then it shipped.'), 'He said "done."')
        self.assertEqual(first_sentence("The rollout starts on Dec. 21. More later."), "The rollout starts on Dec. 21.")

    def test_issue_with_stories_from_other_weeks_does_not_claim_a_date_range(self):
        items = [item(9, 3, first_seen="2026-12-08T06:00:00+00:00"),
                 item(8, 2, first_seen="2026-11-30T06:00:00+00:00")]  # a backlog from an earlier week
        with TemporaryDirectory() as tmp:
            _, site = self.build(Path(tmp), items, [])
            index = (site / "index.html").read_text()
        self.assertIn("Week of December 14, 2026", index)
        self.assertNotIn("Stories from", index)

    def test_unknown_tier_still_shows_the_story(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "digest/2026/2026-W51.md"
            path.parent.mkdir(parents=True)
            path.write_text("## SECURITY\n### [Typo](https://example.org/t)\n- **Tier:** Must\n"
                            "### [Odd](https://example.org/o)\n- **Tier:** urgent\n- **Rank:** ²\n")
            _, stories = parse_edition(path)
            (root / "web").mkdir()
            build_site(root / "digest", root / "web", root / "_site", None, NOW)
            html = (root / "_site/index.html").read_text()
        self.assertEqual([(s.tier, s.rank) for s in stories], [("must", 0), ("worth", 0)])
        for title, url in (("Typo", "https://example.org/t"), ("Odd", "https://example.org/o")):
            self.assertEqual(html.count(f'<a href="{url}">{title}</a>'), 1)

    def test_this_week_lists_unpublished_earlier_items_apart_and_escapes_links(self):
        live = [dict(item(4, 3, title="This week's"), edition=None, first_seen="2026-12-16T06:00:00+00:00"),
                dict(item(5, 0, title="Low <i>", url="javascript:alert(1)"), edition=None,
                     first_seen="2026-12-15T06:00:00+00:00"),
                dict(item(6, 3, title="Left over"), edition=None, first_seen="2026-12-10T06:00:00+00:00")]
        with TemporaryDirectory() as tmp:
            _, site = self.build(Path(tmp), [item(9, 3)], [], live)
            week = (site / "live.html").read_text()
            index = (site / "index.html").read_text()
        self.assertIn("2 stories so far", week)
        # This Monday's issue exists, so the leftover is not waiting for it.
        waiting = week.index("Not in an issue yet")
        self.assertNotIn("has not been built", week)
        self.assertNotIn("Stories from this week", week)  # they are for the next issue, as the page says
        self.assertIn("Collected before Monday and not in an issue yet. The next build considers them "
                      "for its issue.", week)
        self.assertLess(week.index("This week&#x27;s"), waiting)
        self.assertGreater(week.index("Left over"), waiting)
        self.assertIn("Low &lt;i&gt;", week)
        self.assertNotIn("javascript:", week)
        self.assertIn('data-built="2026-12-16T06:00:00+00:00"', week)  # newest story, not build time
        self.assertIn("Next issue · Monday, December 21", index)
        self.assertIn("2 stories collected", index)  # the banner leaves out last week's leftovers

    def test_this_week_names_a_late_issue_as_the_next_one(self):
        live = [dict(item(4, 3, title="This week's"), edition=None, first_seen="2026-12-16T06:00:00+00:00"),
                dict(item(6, 3, title="Left over"), edition=None, first_seen="2026-12-10T06:00:00+00:00")]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path, site = self.build(root, [item(9, 3)], [], live)
            path.unlink()  # Monday's build has not run: the latest issue is W50
            with redirect_stdout(io.StringIO()) as log:
                build_site(root / "digest", root / "web", site, root / "items.jsonl", NOW)
            week = (site / "live.html").read_text()
            index = (site / "index.html").read_text()
        self.assertIn("Next issue · Monday, December 14</b><span>1 story waiting</span>", index)
        self.assertIn("Next issue Monday, December 14", week)
        self.assertIn("1 story waiting", week)
        # This week's stories are not for the late issue but for the one after it.
        self.assertIn("Stories not in an issue yet, newest first, by UTC day. Stories from this week "
                      "are candidates for the issue of Monday, December 21.", week)
        self.assertIn("Waiting for the issue of December 14", week)
        self.assertIn("They are candidates for the issue of Monday, December 14, which has not been built yet.", week)
        self.assertIn("this week's page (2 stories)", log.getvalue())  # both groups on the page

    def test_this_week_does_not_wait_for_an_issue_whose_build_completed_empty(self):
        live = [dict(item(4, 3, title="This week's"), edition=None, first_seen="2026-12-16T06:00:00+00:00"),
                dict(item(6, 3, title="Left over"), edition=None, first_seen="2026-12-10T06:00:00+00:00")]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path, site = self.build(root, [item(9, 3)], [], live)
            path.unlink()  # Monday's build completed with no items, so it wrote no edition
            (root / "pipeline.json").write_text(json.dumps({"last_build_week": "2026-W51"}))
            build_site(root / "digest", root / "web", site, root / "items.jsonl", NOW, root / "pipeline.json")
            week = (site / "live.html").read_text()
            index = (site / "index.html").read_text()
        self.assertIn("Next issue · Monday, December 21", index)
        self.assertIn("Next issue Monday, December 21", week)
        self.assertNotIn("December 14", index[index.index("live-banner"):])
        self.assertNotIn("waiting", week)

    def test_unicode_line_separators_inside_a_record_keep_the_store_readable(self):
        record = dict(item(4, 3, title="Line\u2028separator\u2029title"), edition=None,
                      first_seen="2026-12-16T06:00:00+00:00")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, site = self.build(root, [item(9, 3)], [])
            save_items({record["id"]: record}, root / "items.jsonl")  # written as raw UTF-8
            self.assertEqual(load_items(root / "items.jsonl")[record["id"]]["title"], record["title"])
            build_site(root / "digest", root / "web", site, root / "items.jsonl", NOW)
            self.assertIn("Line\u2028separator", (site / "live.html").read_text())

    def test_this_week_dates_the_last_successful_collection_not_the_build(self):
        with TemporaryDirectory() as tmp:
            _, site = self.build(Path(tmp), [item(9, 3)], [], pipeline={"last_collect": "2026-12-15T06:00:00+00:00"})
            self.assertIn('data-updated="2026-12-15T06:00:00+00:00"', (site / "live.html").read_text())
        with TemporaryDirectory() as tmp:  # no collection recorded yet: no claim at all
            _, site = self.build(Path(tmp), [item(9, 3)], [], pipeline={"last_build_week": "2026-W51"})
            week = (site / "live.html").read_text()
        self.assertNotIn("data-updated", week)
        self.assertNotIn("collected December", week)

    def test_this_week_without_items_says_so(self):
        with TemporaryDirectory() as tmp:
            _, site = self.build(Path(tmp), [item(9, 3)], [])
            self.assertIn("Nothing collected yet this week", (site / "live.html").read_text())
            self.assertNotIn("live-banner", (site / "index.html").read_text())
            self.assertNotIn("60 seconds", (site / "index.html").read_text())


if __name__ == "__main__":
    unittest.main()
