"""Find independent food & coffee spots near a point, using OpenStreetMap (Overpass API, free, no key)."""

from __future__ import annotations

import json
import math
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx

OVERPASS_URLS = [
    "https://overpass.openstreetmap.fr/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

# Handy demo starting points (approximate centers).
PRESETS = {
    "loop": ("The Loop", 41.8837, -87.6278),
    "west-loop": ("West Loop / Fulton Market", 41.8846, -87.6476),
    "pilsen": ("Pilsen", 41.8579, -87.6593),
    "chinatown": ("Chinatown", 41.8525, -87.6320),
    "logan-square": ("Logan Square", 41.9294, -87.7076),
    "andersonville": ("Andersonville", 41.9762, -87.6683),
}

WALK_M_PER_MIN = 80  # ~3 mph

# Chains that OSM often leaves without a `brand` tag.
CHAINS = {"farmer's fridge", "la colombe coffee", "la colombe", "magnolia bakery", "hey tea", "heytea", "molly tea", "intelligentsia coffee", "intelligentsia"}


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _query(lat: float, lon: float, radius: int) -> str:
    around = f"around:{radius},{lat},{lon}"
    return f"""
[out:json][timeout:25];
(
  nwr({around})["amenity"~"^(cafe|restaurant|fast_food|ice_cream)$"]["name"];
  nwr({around})["shop"~"^(bakery|deli|pastry)$"]["name"];
);
out center tags;
"""


def _post(url: str, query: str) -> dict:
    resp = httpx.post(url, data={"data": query}, headers={"User-Agent": "chikey/0.1 (hackathon demo)"}, timeout=12)
    resp.raise_for_status()
    return resp.json()


def _fetch(query: str) -> dict:
    """Ask all the public mirrors at once and take the first answer. Two rounds, since they fail at random."""
    last_err: Exception | None = None
    for _ in range(2):
        pool = ThreadPoolExecutor(len(OVERPASS_URLS))
        try:
            for done in as_completed([pool.submit(_post, url, query) for url in OVERPASS_URLS]):
                try:
                    return done.result()
                except Exception as exc:
                    last_err = exc
        finally:
            pool.shutdown(wait=False, cancel_futures=True)  # don't wait for the slow ones
    raise RuntimeError(f"Overpass API unavailable: {last_err}")


CACHE_DIR = Path(__file__).parent / "data" / "nearby"


def nearby(lat: float, lon: float, radius: int = 800, limit: int = 12) -> list[dict]:
    """Cached on disk, so a pre-computed demo area never depends on Overpass being up."""
    path = CACHE_DIR / f"{lat:.4f}_{lon:.4f}_{radius}_{limit}.json"
    if path.exists():
        return json.loads(path.read_text())
    spots = _search(lat, lon, radius, limit)
    if spots:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(spots, indent=2))
    return spots


def _search(lat: float, lon: float, radius: int, limit: int) -> list[dict]:
    """Independent spots near (lat, lon), closest first. Chains (OSM brand tags) are dropped."""
    data = _fetch(_query(lat, lon, radius))
    places: dict[str, dict] = {}
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        if "brand" in tags or "brand:wikidata" in tags or tags["name"].lower().replace("’", "'") in CHAINS:
            continue
        plat = el.get("lat") or el.get("center", {}).get("lat")
        plon = el.get("lon") or el.get("center", {}).get("lon")
        if plat is None or plon is None:
            continue
        dist = haversine_m(lat, lon, plat, plon)
        street = " ".join(x for x in [tags.get("addr:housenumber"), tags.get("addr:street")] if x)
        place = {
            "id": f"{el['type']}-{el['id']}",
            "name": tags["name"],
            "lat": plat,
            "lon": plon,
            "kind": tags.get("amenity") or tags.get("shop"),
            "cuisine": (tags.get("cuisine") or "").replace(";", ", ").replace("_", " "),
            "address": street,
            "website": tags.get("website") or tags.get("contact:website") or "",
            "opening_hours": tags.get("opening_hours", ""),
            "distance_m": round(dist),
            "walk_min": max(1, round(dist / WALK_M_PER_MIN)),
        }
        key = place["name"].lower()
        if key not in places or places[key]["distance_m"] > dist:  # dedupe same name
            places[key] = place
    return sorted(places.values(), key=lambda p: p["distance_m"])[:limit]
