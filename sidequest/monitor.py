"""Follow a spot: save a baseline of what the web says, re-run later, alert on what's new.

Same pattern as the tavily-monitor skill: fixed queries + saved snapshot; a new URL is the alert.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from lore import ask_json, lore_queries, tavily

MONITOR_DIR = Path(__file__).parent / "data" / "monitors"


def _path(place_id: str) -> Path:
    return MONITOR_DIR / (re.sub(r"[^a-zA-Z0-9_-]", "_", place_id) + ".json")


def _watch_queries(place: dict) -> dict[str, dict]:
    q = lore_queries(place)
    # Re-run the news-ish searches only, limited to the past week.
    return {
        "critic": {**q["critic"], "time_range": "week", "search_depth": "basic"},
        "status": {**q["status"], "time_range": "week"},
    }


def _run(queries: dict[str, dict]) -> list[dict]:
    results = []
    for kwargs in queries.values():
        try:
            for r in tavily().search(**kwargs).get("results", []):
                results.append({"url": r["url"], "title": r.get("title", ""), "content": (r.get("content") or "")[:600]})
        except Exception as exc:
            print(f"[monitor] search failed: {exc}")
    return results


def follow(place: dict) -> dict:
    queries = _watch_queries(place)
    baseline = _run(queries)
    record = {
        "place": place,
        "queries": queries,
        "snapshot": sorted({r["url"] for r in baseline}),
        "followed_at": time.strftime("%Y-%m-%d %H:%M"),
        "last_checked": time.strftime("%Y-%m-%d %H:%M"),
    }
    MONITOR_DIR.mkdir(parents=True, exist_ok=True)
    _path(place["id"]).write_text(json.dumps(record, indent=2))
    return {"followed": place["name"], "baseline_urls": len(record["snapshot"])}


def list_follows() -> list[dict]:
    if not MONITOR_DIR.exists():
        return []
    return [json.loads(p.read_text()) for p in sorted(MONITOR_DIR.glob("*.json"))]


ALERT_SCHEMA = {
    "type": "object",
    "properties": {"level": {"type": "string", "enum": ["urgent", "news", "none"]}, "message": {"type": "string"}},
    "required": ["level", "message"],
}


def _summarize(place: dict, new_items: list[dict]) -> dict:
    return ask_json(
        "You write one-line alerts for someone who follows a Chicago food spot. Use only the given "
        "items, and only if they are about this exact place. Level: 'urgent' if it closed, is closing, "
        "or moved; 'news' for press, new dishes, pop-ups; 'none' if nothing is really about this place.",
        f"Place: {place['name']} ({place.get('address', '')})\nNew items:\n{json.dumps(new_items, indent=2)}",
        ALERT_SCHEMA,
    )


def check_all() -> list[dict]:
    """Re-run every followed spot's searches. Only URLs not in the last snapshot are alerts."""
    alerts = []
    for record in list_follows():
        current = _run(record["queries"])
        old = set(record["snapshot"])
        new_items = [r for r in current if r["url"] not in old]
        if new_items:
            summary = _summarize(record["place"], new_items)
            if summary.get("level") != "none":
                alerts.append({
                    "place": record["place"]["name"],
                    **summary,
                    "links": [{"url": r["url"], "title": r["title"]} for r in new_items],
                })
        record["snapshot"] = sorted(old | {r["url"] for r in current})
        record["last_checked"] = time.strftime("%Y-%m-%d %H:%M")
        _path(record["place"]["id"]).write_text(json.dumps(record, indent=2))
    return alerts
