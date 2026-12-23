"""Keep collected items and source health as small, diffable JSON files in git.

Article text is used only while summarizing and is never stored.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

ITEMS_PATH = Path("data/items.jsonl")
SOURCES_PATH = Path("data/sources.json")
PIPELINE_PATH = Path("data/pipeline.json")

# Field order is fixed so each line diffs cleanly between runs.
ITEM_FIELDS = (
    "id", "url", "title", "source", "kind", "published", "first_seen",
    "bucket", "score", "relevance", "summary", "why_it_matters", "actions", "edition",
)


def read_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    """Yield one record per line. Records end only at "\n": a JSON string may hold
    U+2028 or other characters that str.splitlines() would treat as line breaks."""
    for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):
        if not line.strip():
            continue
        try:
            yield json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{number}: invalid JSON: {exc}") from exc


def load_items(path: Path = ITEMS_PATH) -> dict[str, dict[str, Any]]:
    """Return stored items keyed by id."""
    if not path.exists():
        return {}
    return {item["id"]: item for item in read_jsonl(path)}


def save_items(items: dict[str, dict[str, Any]], path: Path = ITEMS_PATH) -> None:
    """Write items oldest first, one JSON object per line."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = sorted(items.values(), key=lambda it: (it.get("first_seen") or "", it["id"]))
    lines = [json.dumps({f: row.get(f) for f in ITEM_FIELDS}, ensure_ascii=False) for row in rows]
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    tmp.replace(path)


def load_sources(path: Path = SOURCES_PATH) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_sources(sources: dict[str, dict[str, Any]], path: Path = SOURCES_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sources, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def load_pipeline(path: Path = PIPELINE_PATH) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_pipeline(state: dict[str, Any], path: Path = PIPELINE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
