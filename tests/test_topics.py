from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.analyze import analyze, bucket_item
from scripts.build_digest import build_digest
from scripts.build_site import parse_stories


class TopicTest(unittest.TestCase):
    def test_title_and_publisher_signals(self):
        cases = [
            ("15 years of investing in Colombia’s talent and future",
             "https://blog.google/company-news/outreach-and-initiatives/google-org/colombia/", "company news"),
            ("Watermark-Free Provenance of Generative Media: Passive Detection", "", "security"),
            ("AI Security Engineering: Foundations", "", "security"),
            ("New perspectives on creative education", "https://example.com/initiative/?key=x402", "other"),
            ("Research funding for schools", "", "research"),
            ("Funding rates for perpetuals", "", "trading"),
            ("Security review of the new MCP skill", "", "security"),
            ("Payments via x402", "https://github.com/BankrBot/skills/commit/abc", "payments"),
            ("Weekly sync", "https://github.com/BankrBot/skills/commit/abc", "skills"),
            ("v1.0", "https://github.com/erc-8004/erc-8004-contracts/releases/v1.0", "erc8004"),
            ("Release", "https://[broken", "other"),
            ("A new region", "https://blog.google/innovation-and-ai/infrastructure-and-cloud/update/", "cloud"),
        ]
        for title, url, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(bucket_item(title, url), expected)

    def test_new_topics_survive_weekly_digest_and_site(self):
        items = [
            dict(title="Evaluating language models", url=""),
            dict(title="Introducing a feature", url="https://blog.google/products/example/"),
            dict(title="New region", url="https://aws.amazon.com/blogs/aws/region/"),
            dict(title="New offices", url="https://blog.google/company-news/offices/"),
        ]
        result = analyze(items)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "digest/2026/2026-W49.md"
            with patch("scripts.build_digest.iso_week_path", return_value=output), \
                 patch("scripts.build_digest.Path", side_effect=lambda p: root / p):
                build_digest(items, result["buckets"])
            self.assertEqual([s.topic for s in parse_stories(output)],
                             ["Research", "Products", "Cloud", "Company News"])
