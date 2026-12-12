"""ChiKey: FastAPI backend.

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
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).parent))
load_dotenv(find_dotenv())

import chat  # noqa: E402
import lore  # noqa: E402
import places  # noqa: E402

app = FastAPI(title="ChiKey")
STATIC = Path(__file__).parent / "static"


class PlaceIn(BaseModel):
    place: dict
    refresh: bool = False


class Turn(BaseModel):
    role: str
    text: str = Field(max_length=600)


class ChatIn(BaseModel):
    messages: list[Turn] = Field(min_length=1, max_length=12)
    area: str = Field("Chicago", max_length=80)
    lat: float | None = None
    lon: float | None = None
    profile: dict = {}
    mode: str = Field("discover", max_length=12)


app.mount("/static", StaticFiles(directory=STATIC), name="static")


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


@app.post("/api/chat")
def chat_turn(body: ChatIn):
    try:
        return chat.respond([t.model_dump() for t in body.messages], body.area, body.lat, body.lon, body.profile, body.mode)
    except Exception as exc:
        print(f"[chat] {exc}")
        raise HTTPException(502, f"{type(exc).__name__}: {str(exc)[:160]}")
