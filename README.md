# Agent Weekly Digest (LLM Summaries)

A small, production-friendly pipeline that:
1) collects new items from RSS/Atom + GitHub (releases/commits) **every day**,
2) deduplicates them and keeps only posts from the last 14 days it has not seen,
3) fetches article text (used for the summary, never stored),
4) summarizes each item once with OpenAI (Responses API), with a 0-3 relevance rating,
5) builds the week's Markdown edition on the first run of each ISO week (normally Monday);
   Digest output below says which items it takes,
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

python scripts/run_weekly.py           # collect; build this week's edition once per ISO week
python scripts/run_weekly.py collect   # gather and summarize new items only
python scripts/run_weekly.py build     # rebuild this week's edition from stored items
python scripts/run_weekly.py all       # collect, then rebuild this week's edition
```

Digest output: `digest/<YEAR>/<YEAR>-W<WW>.md`. An edition's issue date is the
Monday of its ISO week, even when the build runs later. An edition's candidates
are the items already assigned to it, plus the stored items not yet in an
edition that were collected before 00:00 UTC on its issue date: normally the
Monday–Sunday before, plus any older item that no earlier edition took. The
ranking (see Configuration) decides which candidates appear. Items from the
issue date itself wait for the next edition. Building again in the same week
ranks all candidates again, so a story already in the edition can change rank
or drop out, and an earlier item the first build missed can join.

## Data

Everything the pipeline remembers lives in git as text:

- `data/items.jsonl` — one summarized item per line, with the edition it is
  assigned to. Every candidate of an edition is assigned to it, also when the
  ranking leaves it out of the issue.
- `data/sources.json` — each source's last check, last success, item count and
  consecutive failures.
- `data/pipeline.json` — `last_build_week`: the last week whose build
  completed, also when it found no items. `auto` builds a week until it is
  `last_build_week`. A build writes the edition file and `digest/README.md`,
  then saves which items went into the edition, and sets `last_build_week`
  last, so a build that fails at any step is retried by the next run that
  week. If no build of the week finishes, its stories go into the next week's
  edition instead. A retry writes the brief again, so its wording can change.
  `last_collect`: the start time of the last collection run that read at least
  one source and finished. A run that stops with an error (no API key, or
  every summary failed) leaves it unchanged. Each source's own result is in
  `data/sources.json`.

## GitHub Actions setup

Add these repo secrets:
- `OPENAI_API_KEY` (required)
- `GITHUB_TOKEN` is provided automatically by GitHub Actions

The **Digest pipeline** workflow is scheduled twice a day, at 05:23 and 11:47 UTC.
GitHub often starts scheduled runs hours late and sometimes skips them, so the
second run is a backup; when both run, the later one only collects. The first
run of each ISO week also builds that week's edition. If that build fails, the
next run builds it again (see `last_build_week` under Data). Run it by hand
from Actions → "Digest pipeline" → Run workflow: `auto` (the default),
`collect`, `build` to rebuild this week's edition from stored items without
collecting, or `all` to collect and then rebuild.

If a source fails six runs in a row (about three days at two runs a day), the
run fails with an error naming the source, so GitHub notifies you. The site is
still published. Fix or remove the source in `sources.yaml`.

## Configuration

Edit `sources.yaml` to add RSS feeds and GitHub repos to track. A newly added
feed contributes only its posts from the last 14 days, not its whole history.
Posts without a readable date are treated as new.

Stories are grouped by topic using terms in the headline, then by known
publisher sections or repositories. Unmatched stories appear under Other.
`rank_key` in `scripts/analyze.py` ranks the stories, and `assign_tiers` there
sorts them into tiers and holds the per-topic limits. A story over its topic's
worth-reading limit moves to In brief; stories over the In brief or Shipped
limit are left out of the issue.

## Notes

- This project uses the OpenAI API key.
- Stored items are not summarized again: each run summarizes only the items it
  has not stored yet.

## Digest website

Build the static site from the weekly Markdown files and preview it locally
with Python 3.9 or later.

```bash
python3 scripts/build_site.py
python3 -m http.server 8000 --directory _site
```

Open <http://localhost:8000/>. Pages:

- **Latest issue** (homepage) and a permanent page per week in the archive.
  The masthead and the archive show the issue date (see Digest output above).
  When every story in an issue was collected in the Monday–Sunday before it, they
  also show those days; otherwise they show "Week of" and the issue date.
  Issues with tier metadata (**Tier** lines in the Markdown) show these
  sections in this order, each only when the issue has content for it:
  **The week in 60 seconds** (the brief, which opens the issue when it is
  available: a short list of points written when the issue is built, from its
  Must read and worth-reading stories, or from its highest-ranked stories when
  it has neither), **Must read** (the highest-ranked stories rated relevant, as
  cards), the other relevant stories as a linked headline and one sentence,
  **In brief** (one line each) and **Shipped** (a table of GitHub releases and
  commits). When an issue has no Must read story, its highest-ranked
  worth-reading story takes that place as **Top story**. A topic with several
  worth-reading stories gets its own section. Stories from the other topics
  share one section, **Also worth reading**, or **Worth reading** when no topic
  has several. Issues without tier metadata keep the original layout: topic
  sections of full story cards.
- **This week** (`live.html`): the stories not yet assigned to an issue,
  grouped by UTC day. A story an issue considered but left out (see the tier
  limits above) is assigned to it too, so it is not listed again. The page is
  rebuilt with the site; `.github/workflows/pages.yml` sets when. It is built
  with absolute dates; `web/live.js` relabels Today and Yesterday, the
  highlighted day and "Last collected …" for the reader's own date and time
  zone. "Last collected" is `last_collect` (see Data; absent until one is
  recorded); when it is old (`STALE_HOURS` in `web/live.js`), the page says
  newer stories may be missing. Stories that arrived after the version of the
  page a reader last saw are marked New (remembered in that browser's
  localStorage only). Stories collected before this Monday and not yet assigned
  are listed apart. While this Monday's issue has not been built (a build that
  found no stories counts), they are its candidates: this page and the homepage
  banner name it as the next issue and count them.
- **Archive**.

Rebuilding a week (`run_weekly.py build` or `all`) writes a new brief. Issues
built before the brief was added have none. A newer issue has no brief only
when writing it fails (no API key, an API error, or too few
usable points; see `write_brief` in `scripts/summarize_openai.py`); the issue is
then published without one.

Fonts and cover art ship with the site. Building it requires only the Python
standard library.

For GitHub Pages, select **Settings → Pages → Build and deployment → Source →
GitHub Actions**. Once the changes are on `main`, the **Digest website**
workflow publishes the site on the triggers listed in
`.github/workflows/pages.yml`, including a manual run. Only `_site/` is uploaded.

Run the checks with `python3 -m unittest discover -s tests`. The pipeline tests
are skipped unless `requirements.txt` is installed. `tests/test_live_js.py` runs
`web/live.js` in Node (`tests/live_dom.js`) and is skipped when `node` is not
on the PATH, except in CI, where it fails instead (GitHub's Ubuntu runners have
Node).
