"""Chat discovery: a plain-language request -> independent spots and events, each with a cited source.

1. Claude turns the conversation into a search (or asks one question back).
2. Tavily searches press, diner reviews and the open web in parallel.
3. Claude picks places named in those sources. Picks without a real source are dropped in code.
4. OpenStreetMap (Nominatim) puts them on the map.
"""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

import lore
import places

INTENT_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["search", "ask"]},
        "query": {"type": "string", "description": "What to find, 2-6 words, e.g. 'matcha latte cafe'. Empty if asking."},
        "area": {"type": "string", "description": "Chicago neighborhood the user named, else empty."},
        "reply": {"type": "string", "description": "If asking: one short friendly question. Else empty."},
    },
    "required": ["action", "query", "area", "reply"],
}

PICKS_SCHEMA = {
    "type": "object",
    "properties": {
        "reply": {"type": "string", "description": "One short sentence, under 12 words."},
        "picks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "kind": {"type": "string", "enum": ["cafe", "restaurant", "bakery", "bar", "shop", "arts", "park", "event"]},
                    "when": {"type": "string", "description": "Itinerary time like '1:00 PM', or an event's date from a source, else empty."},
                    "neighborhood": {"type": "string"},
                    "address": {"type": "string", "description": "Street address from a source for the branch nearest the visitor's area, else empty."},
                    "why": {"type": "string", "description": "Why this fits, in under 12 words."},
                    "try_this": {"type": "string", "description": "Item a source names, else empty."},
                    "source_ids": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["name", "kind", "when", "neighborhood", "address", "why", "try_this", "source_ids"],
            },
        },
    },
    "required": ["reply", "picks"],
}


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _named(name: str, source: dict) -> bool:
    """Does the source name this place? Exact name, or every distinctive word of it."""
    text = _norm(source["title"] + source["content"] + source["url"])
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if len(w) > 3]
    return bool(_norm(name)) and (_norm(name) in text or (len(words) >= 2 and all(w in text for w in words)))


def _search(query: str, area: str, recent: bool = False) -> list[dict]:
    where = f"{area} Chicago" if area and area != "Chicago" else "Chicago"
    searches = [
        {"query": f"best {query} {where}", "include_domains": lore.CRITIC_DOMAINS, "search_depth": "advanced", "max_results": 6},
        {"query": f"{query} {where}", "include_domains": lore.LOCAL_DOMAINS, "search_depth": "advanced", "max_results": 6},
        {"query": f"best independent {query} near {where}", "search_depth": "basic", "max_results": 6},
    ]

    def run(kwargs):
        try:
            if recent:
                kwargs = {**kwargs, "time_range": "month"}
            return lore.tavily().search(**kwargs).get("results", [])
        except Exception as exc:
            print(f"[chat] search failed: {exc}")
            return []

    with ThreadPoolExecutor(max_workers=3) as pool:
        batches = list(pool.map(run, searches))
    sources, seen = [], set()
    for r in (r for batch in batches for r in batch):
        if r.get("url") and r["url"] not in seen:
            seen.add(r["url"])
            sources.append({"id": len(sources) + 1, "url": r["url"], "title": r.get("title", ""),
                            "content": (r.get("content") or "")[:1500]})
    return sources


def _center(neighborhood: str) -> tuple[float, float] | None:
    return next(((la, lo) for n, la, lo in places.PRESETS.values() if n.lower() == neighborhood.lower()), None)


def _locate(pick: dict, near: tuple[float, float] | None) -> dict | None:
    """Find a pick on the map: the sourced address first, else the branch closest to `near`.
    Nominatim allows one request per second."""
    queries = ([(f"{pick['address']}, Chicago, IL", False)] if pick["address"] else []) + [(f"{pick['name']}, Chicago, IL", True)]
    for q, by_name in queries:
        try:
            time.sleep(1)
            hits = httpx.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": q, "format": "jsonv2", "limit": 10, "addressdetails": 1,
                        "viewbox": "-87.95,42.03,-87.52,41.64", "bounded": 1},
                headers={"User-Agent": "chikey/0.1 (hackathon demo)"}, timeout=8,
            ).json()
        except Exception as exc:
            print(f"[chat] geocode failed: {exc}")
            return None
        if by_name:  # must be a business, not a street that happens to share the name
            hits = [h for h in hits if h.get("category") in ("amenity", "shop", "tourism", "leisure", "craft", "historic")]
            if near:
                hits.sort(key=lambda h: places.haversine_m(*near, float(h["lat"]), float(h["lon"])))
            # "In Pilsen" but the only match is miles away means it is some other branch.
            home = _center(pick.get("neighborhood", ""))
            if home:
                hits = [h for h in hits if places.haversine_m(*home, float(h["lat"]), float(h["lon"])) < 3000]
        if hits:
            a = hits[0].get("address", {})
            return {"lat": float(hits[0]["lat"]), "lon": float(hits[0]["lon"]),
                    "address": " ".join(x for x in [a.get("house_number"), a.get("road")] if x)}
    return None


MODES = {
    "discover": "Pick up to 3, best first. Leave when empty unless it is an event.",
    "surprise": "Pick 3 unexpected, lesser-known finds of different kinds that still suit the taste profile.",
    "adventure": "Plan an itinerary of 3 to 5 stops in visiting order, close to each other, that fits the "
                 "visitor's time, budget and vibe. Put a suggested time in each stop's when.",
}


def respond(messages: list[dict], area: str, lat: float | None, lon: float | None, profile: dict,
            mode: str = "discover") -> dict:
    mode = mode if mode in MODES else "discover"
    talk = "\n".join(f"{m['role']}: {m['text']}" for m in messages[-8:])
    taste = json.dumps({k: profile.get(k) for k in ("dietary", "budget", "experience")})
    intent = lore.ask_json(
        "You are ChiKey, a friendly guide to independent places and events in Chicago: food, drink, "
        "shops, arts, parks and happenings. Turn the conversation into a search. Choose 'search' whenever there is any craving, dish, drink, "
        "mood or kind of place to go on, using earlier turns for follow-ups like 'something "
        "cheaper'. Choose 'ask' only if there is nothing to search for (e.g. just 'hi').",
        f"Mode: {mode}. {MODES[mode]}\nCurrent area: {area}\nTaste profile: {taste}\nConversation:\n{talk}",
        INTENT_SCHEMA,
    )
    if intent["action"] == "ask":
        return {"reply": intent["reply"], "picks": []}

    area = intent["area"] or area
    recent = bool(re.search(r"today|tonight|weekend|event", messages[-1]["text"], re.I))
    sources = _search(intent["query"], area, recent)
    if not sources:
        return {"reply": "I couldn't find anything written about that. Try another craving?", "picks": []}
    answer = lore.ask_json(
        "You are ChiKey. Using ONLY the numbered sources, choose places or events for this visitor. "
        f"{MODES[mode]} Today is {time.strftime('%A %Y-%m-%d')}; never include an event unless a source "
        "dates it today or later. Rules: the place must be named in the cited source, be in Chicago and be independent "
        "or family-run (no national or large chains). Prefer places in or near the visitor's area. "
        "Write each name exactly as the source does, and don't say how many you picked. Skip places "
        "described as closed. Only call a place part of a neighborhood if its "
        "address there appears in a source. Never invent a dish, address or dietary claim; only claim a "
        "diet or price fit if a source says so. Write to the visitor, never about 'sources'. If "
        "nothing fits, return no picks and say so plainly.",
        f"Area: {area}\nTaste profile: {taste}\nConversation:\n{talk}\n\nSOURCES:\n" + "\n\n".join(
            f"[{s['id']}] {s['title']}\n{s['url']}\n{s['content']}" for s in sources),
        PICKS_SCHEMA,
    )

    picks = []
    for p in answer["picks"]:
        cited = [s for s in sources if s["id"] in p["source_ids"]]
        # Keep only sources that really name the place; no such source, no pick.
        cited = [s for s in cited if _named(p["name"], s)]
        if not cited or p["name"].lower() in places.CHAINS:
            continue
        p["sources"] = [{"id": s["id"], "url": s["url"], "title": s["title"]} for s in cited]
        picks.append(p)
    picks = picks[:5 if mode == "adventure" else 3]

    # Center of the neighborhood being asked about, else the visitor.
    near = _center(area) or ((lat, lon) if lat is not None and lon is not None else None)
    for p in picks:
        spot = _locate(p, near)
        p["lat"], p["lon"] = (spot["lat"], spot["lon"]) if spot else (None, None)
        p["address"] = (spot or {}).get("address") or p["address"]
        p["id"] = "chat-" + _norm(p["name"] + p["address"])
        if spot and lat is not None and lon is not None:
            p["distance_m"] = round(places.haversine_m(lat, lon, spot["lat"], spot["lon"]))
            p["walk_min"] = max(1, round(p["distance_m"] / places.WALK_M_PER_MIN))

    for p in picks:  # don't keep a neighborhood label the map contradicts
        home = _center(p["neighborhood"])
        if home and p["lat"] is not None and places.haversine_m(*home, p["lat"], p["lon"]) > 2500:
            p["neighborhood"] = ""
    if mode != "adventure":  # an itinerary keeps its order
        picks.sort(key=lambda p: p.get("distance_m", 0) > 3000)  # far ones last, order otherwise kept

    reply = answer["reply"]
    if len(picks) < min(len(answer["picks"]), 5 if mode == "adventure" else 3):  # the reply mentions dropped picks
        reply = ("Here's what I could back up with a source." if picks
                 else "I couldn't back anything up with a source. Try asking another way?")
    return {"reply": reply, "picks": picks, "area": area}
