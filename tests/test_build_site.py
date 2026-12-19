from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.build_digest import build_digest
from scripts.build_site import Story, build_site, parse_stories, render_story


class DigestWebsiteTest(unittest.TestCase):
    def test_ambiguous_source_urls_render_as_plain_stories(self):
        for url in (r"https://example.org/a\b", "https://name@example.org/a", "https://example.org/a\tb"):
            with self.subTest(url=url):
                story = render_story(Story("Research", "Article", url))
                self.assertIn("Article", story)
                self.assertNotIn("href=", story)

    def test_existing_format_through_to_archive(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            digest = root / "digest"
            assets = root / "web"
            assets.mkdir()
            (assets / "style.css").write_text("body {}")
            item = dict(title="An [agent] <tool>", url="https://example.org/a_(b)",
                        summary="What changed & why", why_it_matters="<context>",
                        actions=["Compare <results>"])
            new = digest / "2026/2026-W01.md"
            with patch("scripts.build_digest.iso_week_path", return_value=new), \
                 patch("scripts.build_digest.Path", side_effect=lambda p: root / p):
                build_digest([item], {"skills": [item]})
            old = digest / "2025/2025-W52.md"
            old.parent.mkdir()
            old.write_text("## SECURITY\n### [Older](javascript:alert(1))\n"
                           "### [Another item](https://[broken)\n")

            output = root / "_site"
            build_site(digest, assets, output)
            self.assertEqual(parse_stories(new)[0].title, item["title"])
            latest = (output / "index.html").read_text()
            self.assertEqual(latest, (output / "2026-W01.html").read_text())
            self.assertIn("<h4>Follow-ups</h4>", latest)  # under the h3 lead story
            self.assertIn("Top story", latest)  # nothing was rated relevant enough for Must read
            for content in ("2025-12-29", "An [agent] &lt;tool&gt;", item["url"],
                            "&lt;context&gt;", "Compare &lt;results&gt;", "What changed &amp; why"):
                self.assertIn(content, latest)
            older = (output / "2025-W52.html").read_text()
            self.assertIn("Older", older)
            self.assertNotIn("javascript:", older)
            self.assertIn("Another item", older)
            self.assertNotIn("https://[broken", older)
            archive = (output / "archive.html").read_text()
            self.assertLess(archive.index("2026-W01.html"), archive.index("2025-W52.html"))
            self.assertTrue((output / "assets/style.css").is_file())
