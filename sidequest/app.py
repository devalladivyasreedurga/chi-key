"""Chicago Side Quest: FastAPI backend.

Run from the repo root:
    uv run uvicorn app:app --app-dir sidequest --reload
then open http://localhost:8000
"""

from __future__ import annotations

import sys
from pathlib import Path

from dotenv import find_dotenv, load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).parent))
load_dotenv(find_dotenv())

import lore  # noqa: E402
import monitor  # noqa: E402
import places  # noqa: E402

app = FastAPI(title="Chicago Side Quest")
STATIC = Path(__file__).parent / "static"


class PlaceIn(BaseModel):
    place: dict
    refresh: bool = False


class QuestIn(BaseModel):
    place_ids: list[str]
    places: list[dict]
    minutes: int = 45
    prefs: str = ""


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/presets")
def presets():
    return [{"key": k, "name": n, "lat": la, "lon": lo} for k, (n, la, lo) in places.PRESETS.items()]


@app.get("/api/nearby")
def nearby(lat: float, lon: float, radius: int = 800, limit: int = 12):
    try:
        return places.nearby(lat, lon, radius, limit)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))


@app.post("/api/card")
def card(body: PlaceIn):
    try:
        return lore.get_card(body.place, refresh=body.refresh)
    except Exception as exc:  # show the reason in the UI instead of a bare 500
        print(f"[card] {body.place.get('name')}: {exc}")
        raise HTTPException(502, f"{type(exc).__name__}: {str(exc)[:160]}")


@app.post("/api/quest")
def quest(body: QuestIn):
    by_id = {p["id"]: p for p in body.places}
    cards = [lore.get_card(by_id[pid]) for pid in body.place_ids if pid in by_id]
    if not cards:
        raise HTTPException(400, "No spots to plan with yet.")
    return lore.plan_quest(cards, body.minutes, body.prefs)


@app.post("/api/follow")
def follow(body: PlaceIn):
    return monitor.follow(body.place)


@app.get("/api/follows")
def follows():
    return [{"name": r["place"]["name"], "followed_at": r["followed_at"], "last_checked": r["last_checked"]} for r in monitor.list_follows()]


@app.post("/api/monitor/check")
def check():
    return monitor.check_all()
