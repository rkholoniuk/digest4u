"""Track source health across runs and fail loudly when a source stays broken.

Run `python -m scripts.health` after a collect to exit non-zero when any source
has failed FAIL_AFTER runs in a row (about three days with two runs a day).
"""
from __future__ import annotations

import sys
from typing import Any

if __package__ in (None, ""):
    from pathlib import Path

    sys.path.append(str(Path(__file__).resolve().parents[1]))
    __package__ = "scripts"

from .store import load_sources

FAIL_AFTER = 6


def update_health(previous: dict[str, dict[str, Any]], reports: list[dict[str, Any]],
                  now: str, configured: set[str]) -> dict[str, dict[str, Any]]:
    """Fold this run's reports into the stored record; drop sources no longer configured."""
    health = {name: dict(rec) for name, rec in previous.items() if name in configured}
    for rep in reports:
        rec = health.setdefault(rep["name"], {"consecutive_failures": 0, "last_ok": None})
        rec["last_checked"] = now
        rec["last_count"] = rep["count"]
        if rep["ok"]:
            rec["consecutive_failures"] = 0
            rec["last_ok"] = now
            rec["last_error"] = ""
        else:
            rec["consecutive_failures"] = rec.get("consecutive_failures", 0) + 1
            rec["last_error"] = rep["error"]
    return health


def broken(health: dict[str, dict[str, Any]]) -> list[str]:
    return sorted(n for n, rec in health.items() if rec.get("consecutive_failures", 0) >= FAIL_AFTER)


def main() -> int:
    health = load_sources()
    for name, rec in sorted(health.items()):
        if rec.get("consecutive_failures"):
            # GitHub Actions shows these as annotations on the run.
            print(f"::warning title=Source failing::{name}: {rec.get('last_error')} "
                  f"({rec['consecutive_failures']} runs in a row, last OK {rec.get('last_ok') or 'never'})")
    bad = broken(health)
    for name in bad:
        print(f"::error title=Source broken::{name} has failed {health[name]['consecutive_failures']} "
              f"runs in a row: {health[name].get('last_error')}. Fix or remove it in sources.yaml.")
    if not bad:
        print(f"No source has failed {FAIL_AFTER} runs in a row ({len(health)} checked).")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
