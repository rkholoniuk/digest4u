# Agent Weekly Digest (LLM Summaries)

A small, production-friendly pipeline that:
1) collects new items from RSS/Atom + GitHub (releases/commits),
2) deduplicates + stores state in SQLite,
3) optionally fetches article text,
4) summarizes with OpenAI (Responses API),
5) generates a weekly Markdown digest,
6) commits updates automatically via GitHub Actions.

## Quick start (local)

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Set OpenAI key (required for summaries)
export OPENAI_API_KEY="sk-...."
export OPENAI_MODEL="gpt-4o-mini"

python scripts/run_weekly.py
```

Digest output: `digest/<YEAR>/<YEAR>-W<WW>.md`

## GitHub Actions setup

Add these repo secrets:
- `OPENAI_API_KEY` (required)
- `GITHUB_TOKEN` is provided automatically by GitHub Actions

Then run:
- Actions → "Weekly Digest" → Run workflow
or wait for the Monday schedule.

## Configuration

Edit `sources.yaml` to add RSS feeds and GitHub repos to track.

Stories are grouped by topic using terms in the headline, then by known
publisher sections or repositories. Unmatched stories appear under Other.

## Notes

- This project uses the OpenAI API key.
- Summaries are cached in SQLite; you only pay once per URL.

## Digest website

Build the static site from the weekly Markdown files and preview it locally
with Python 3.9 or later.

```bash
python3 scripts/build_site.py
python3 -m http.server 8000 --directory _site
```

Open <http://localhost:8000/>. The homepage shows the newest edition. Each
week has a permanent link in the archive. Fonts and cover art ship with the
site. Building it requires only the Python standard library.

For GitHub Pages, select **Settings → Pages → Build and deployment → Source →
GitHub Actions**. Once the changes are on `main`, the **Digest website**
workflow can publish the site manually, after a successful **Weekly Digest**
run, or after changes to the site or digest files on `main`. Only `_site/`
is uploaded.

Run the site checks with `python3 -m unittest discover -s tests`.
