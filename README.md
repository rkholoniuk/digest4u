# Agent Weekly Digest (LLM Summaries)

A small, production-friendly pipeline that:
1) collects new items from RSS/Atom + GitHub (releases/commits) **every day**,
2) deduplicates them and keeps only posts from the last 14 days it has not seen,
3) fetches article text (used for the summary, never stored),
4) summarizes each item once with OpenAI (Responses API), with a 0-3 relevance rating,
5) builds the week's Markdown edition on the first run of each ISO week (normally Monday),
   from everything collected since the last edition,
6) commits updates automatically via GitHub Actions.

Collecting daily matters: busy feeds list only their latest posts. In December 2026
the Google Blog feed covered 1.4 days and the AWS Machine Learning feed 3.3 days,
so a once-a-week fetch missed most of their posts.

## Quick start (local)

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Set OpenAI key (required for summaries)
export OPENAI_API_KEY="sk-...."
export OPENAI_MODEL="gpt-4o-mini"

python scripts/run_weekly.py           # collect; build this week's edition if it has none
python scripts/run_weekly.py collect   # gather and summarize new items only
python scripts/run_weekly.py all       # collect, then rebuild this week's edition
```

Digest output: `digest/<YEAR>/<YEAR>-W<WW>.md`. An edition takes every stored item
not yet in an edition; building again in the same week adds anything collected since.

## Data

Everything the pipeline remembers lives in git as text:

- `data/items.jsonl` — one summarized item per line, with the edition it went into.
- `data/sources.json` — each source's last check, last success, item count and
  consecutive failures.
- `data/pipeline.json` — the last week a build was attempted, so each week is
  built once, by its first run.

## GitHub Actions setup

Add these repo secrets:
- `OPENAI_API_KEY` (required)
- `GITHUB_TOKEN` is provided automatically by GitHub Actions

The **Digest pipeline** workflow is scheduled twice a day, at 05:23 and 11:47 UTC.
GitHub often starts scheduled runs hours late and sometimes skips them, so the
second run is a backup; when both run, the later one only collects. The first
run of each ISO week also builds that week's edition, so if Monday's runs fail,
Tuesday's makes up for it. Run it by hand from Actions → "Digest pipeline" → Run
workflow: `auto` (the default), `collect`, or `all` to rebuild this week's edition.

If a source fails six runs in a row (about three days at two runs a day), the
run fails with an error naming the source, so GitHub notifies you. The site is
still published. Fix or remove the source in `sources.yaml`.

## Configuration

Edit `sources.yaml` to add RSS feeds and GitHub repos to track. A newly added
feed contributes only its posts from the last 14 days, not its whole history.
Posts without a readable date are treated as new.

Stories are grouped by topic using terms in the headline, then by known
publisher sections or repositories. Unmatched stories appear under Other.
Within a topic, stories are ranked by the summarizer's relevance rating.

## Notes

- This project uses the OpenAI API key.
- Each URL is summarized once, so collecting daily costs the same as weekly.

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
workflow can publish the site manually, after a successful **Digest pipeline**
run, or after changes to the site or digest files on `main`. Only `_site/`
is uploaded.

Run the checks with `python3 -m unittest discover -s tests`. The pipeline tests
are skipped unless `requirements.txt` is installed.
