"""Gather lore for a place with Tavily, then have Claude turn it into a cited lore card."""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from anthropic import Anthropic
from tavily import TavilyClient

MODEL = "claude-sonnet-5-5"
CACHE_DIR = Path(__file__).parent / "data" / "cards"

# "Critics": local publications. "Locals": diner reviews. (Tavily returns no reddit.com results.)
CRITIC_DOMAINS = [
    "chicago.eater.com",
    "chicagoreader.com",
    "blockclubchicago.org",
    "chicagotribune.com",
    "theinfatuation.com",
    "chicagomag.com",
    "timeout.com",
    "suntimes.com",
    "wbez.org",
    "chicagobusiness.com",
]
LOCAL_DOMAINS = ["yelp.com", "tripadvisor.com", "reddit.com"]

# Search-result and list pages mix many businesses (and their "closed right now" labels).
LISTING_PAGES = ("yelp.com/search", "tripadvisor.com/Restaurants-", "?page=")

# Calling a real business closed needs a source that says so in words.
CLOSED_WORDS = re.compile(
    r"permanently closed|closed permanently|closed (?:its|their) doors|closed for good|"
    r"ha(?:s|ve) closed|shuttered|shut down|- CLOSED -", re.I)

_tavily: TavilyClient | None = None
_claude: Anthropic | None = None


def tavily() -> TavilyClient:
    global _tavily
    _tavily = _tavily or TavilyClient()
    return _tavily


def claude() -> Anthropic:
    global _claude
    _claude = _claude or Anthropic()
    return _claude


def _strict(schema: dict) -> dict:
    """Structured outputs need additionalProperties=false on every object."""
    if schema.get("type") == "object":
        schema = {**schema, "additionalProperties": False,
                  "properties": {k: _strict(v) for k, v in schema.get("properties", {}).items()}}
    elif schema.get("type") == "array":
        schema = {**schema, "items": _strict(schema["items"])}
    return schema


def ask_json(system: str, prompt: str, schema: dict, effort: str = "low") -> dict:
    """One Claude call that returns JSON matching `schema`."""
    resp = claude().beta.messages.create(
        model=MODEL,
        max_tokens=8000,  # leaves room for thinking, which is on by default
        system=system,
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": _strict(schema)}},
        messages=[{"role": "user", "content": prompt}],
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # if a request is declined, the API retries it on another model
    )
    if resp.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError(f"Claude stopped early: {resp.stop_reason}")
    return json.loads("".join(b.text for b in resp.content if b.type == "text"))


# ---------- 1. Gather sources (Tavily) ----------

def lore_queries(place: dict) -> dict[str, dict]:
    """The searches we run for a place. Monitor reuses these verbatim."""
    name = place["name"]
    what = place.get("cuisine") or place.get("kind") or "restaurant"
    return {
        "critic": {
            "query": f'"{name}" Chicago {what}',
            "include_domains": CRITIC_DOMAINS,
            "search_depth": "advanced",
            "max_results": 5,
        },
        "local": {
            "query": f'{name} {place.get("address", "")} Chicago reviews',
            "include_domains": LOCAL_DOMAINS,
            "search_depth": "advanced",
            "max_results": 5,
        },
        "status": {
            "query": f'"{name}" Chicago closed OR closing OR moving OR reopening',
            "time_range": "year",
            "search_depth": "basic",
            "max_results": 5,
        },
    }


def gather_sources(place: dict) -> list[dict]:
    """Run the three searches in parallel and return deduplicated, numbered sources."""
    queries = lore_queries(place)

    def run(item):
        kind, kwargs = item
        try:
            return kind, tavily().search(**kwargs).get("results", [])
        except Exception as exc:  # one failed search shouldn't kill the card
            print(f"[tavily] {kind} search failed for {place['name']}: {exc}")
            return kind, []

    with ThreadPoolExecutor(max_workers=3) as pool:
        batches = list(pool.map(run, queries.items()))

    sources: list[dict] = []
    seen: set[str] = set()
    for kind, results in batches:
        for r in results:
            url = r.get("url", "")
            key = url.split("://", 1)[-1].removeprefix("www.").removeprefix("m.").split("?hl=")[0].rstrip("/")
            if not url or key in seen or any(p in url for p in LISTING_PAGES):
                continue
            seen.add(key)
            if kind == "status":  # classify status hits by domain
                kind_ = "local" if any(d in url for d in LOCAL_DOMAINS) else "critic" if any(d in url for d in CRITIC_DOMAINS) else "web"
            else:
                kind_ = kind
            sources.append({
                "id": len(sources) + 1,
                "url": url,
                "title": r.get("title", ""),
                "kind": kind_,
                "published": r.get("published_date", ""),
                "content": (r.get("content") or "")[:1500],
            })
    return sources


# ---------- 2. Build the card (Claude) ----------

SYSTEM = """You are ChiKey: a friendly Chicago local helping visitors and newcomers.
Write a lore card for ONE place, using ONLY the numbered sources you are given.

Rules:
- A source counts only if it is clearly about THIS place: same name AND Chicago, and it fits the
  address, neighborhood or cuisine. Ignore same-name businesses elsewhere. List the ids you used.
- Every story fact, the must-order dish and the status must cite source ids. Never invent dates,
  owners, history or dishes. If the sources don't say it, leave it out.
- If coverage is thin, say so honestly (coverage="thin" or "none") and keep fields short or empty.
- "critics" = sources marked (critic): publications. "locals" = sources marked (local): diner reviews
  on Yelp, Tripadvisor or Reddit. Judge each side only from its own sources.
- Never cite or mention a different business, not even to rule it out. A same-name listing in another
  city or at another Chicago address is a different business unless a source says it is a branch.
- The visitor reads every field. Write about the place, never about your research: no "sources",
  "listed", "provided" or source ids inside the text.
- A "CLOSED" or "Open now" label on a listing is about the hour it was viewed, not a shutdown.
- local_tip is practical advice for a visitor only; leave it empty rather than pad it.
- Status evidence is one short sentence (max 20 words), e.g. "Posting hours as of December 2026."
- Status: "closed" only if a source says it closed permanently and nothing newer contradicts it.
  "open" only if a recent source
  shows the location at THIS address operating. Otherwise "unknown".
- chicago_only = true only for dishes/styles strongly tied to Chicago (Italian beef, Chicago-style
  hot dog, tavern-style or deep-dish pizza, jibarito, Maxwell Street Polish, Rainbow Cone, etc.).
- price_hint, family_owned, dietary and experience: only what a source actually says, with source ids.
  Leave price_hint "" if no prices are mentioned. family_owned is "true" only if a source says it is
  family-run, owner-operated or multi-generation; "false" only if a source shows it is not; else
  "unknown". A dietary tag needs a source naming it ("vegetarian options", "vegan", "halal",
  "gluten-free"); one meatless dish is not enough unless the source calls it vegetarian or vegan.
  Experience tags must match how sources describe the place.
- Voice: warm, specific, short. Plain words. No hype."""

CARD_TOOL = {
    "name": "lore_card",
    "description": "Return the lore card for the place.",
    "input_schema": {
        "type": "object",
        "properties": {
            "hook": {"type": "string", "description": "One punchy line (max ~15 words) on why go here. Empty if coverage is none."},
            "story": {
                "type": "array",
                "description": "1-3 short facts about its history/character.",
                "items": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "source_ids": {"type": "array", "items": {"type": "integer"}},
                    },
                    "required": ["text", "source_ids"],
                },
            },
            "must_order": {
                "type": "object",
                "properties": {
                    "dish": {"type": "string", "description": "Empty if no source names one."},
                    "why": {"type": "string"},
                    "source_ids": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["dish", "why", "source_ids"],
            },
            "local_tip": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "e.g. cash only, go early, how to order. Empty if none."},
                    "source_ids": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["text", "source_ids"],
            },
            "chicago_only": {
                "type": "object",
                "properties": {"value": {"type": "boolean"}, "why": {"type": "string"}},
                "required": ["value", "why"],
            },
            "locals_vs_critics": {
                "type": "object",
                "properties": {
                    "locals": {"type": "string", "enum": ["love", "like", "mixed", "dislike", "unknown"]},
                    "critics": {"type": "string", "enum": ["love", "like", "mixed", "dislike", "unknown"]},
                    "summary": {"type": "string", "description": "One short line on where critics and diners agree or differ."},
                },
                "required": ["locals", "critics", "summary"],
            },
            "status": {
                "type": "object",
                "properties": {
                    "value": {"type": "string", "enum": ["open", "closed", "unknown"]},
                    "evidence": {"type": "string"},
                    "source_ids": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["value", "evidence", "source_ids"],
            },
            "price_hint": {
                "type": "object",
                "properties": {"value": {"type": "string", "enum": ["", "$", "$$", "$$$"]},
                               "source_ids": {"type": "array", "items": {"type": "integer"}}},
                "required": ["value", "source_ids"],
            },
            "family_owned": {
                "type": "object",
                "properties": {"value": {"type": "string", "enum": ["true", "false", "unknown"]},
                               "evidence": {"type": "string", "description": "One short sentence, or empty."},
                               "source_ids": {"type": "array", "items": {"type": "integer"}}},
                "required": ["value", "evidence", "source_ids"],
            },
            "dietary": {
                "type": "array",
                "items": {"type": "object",
                          "properties": {"label": {"type": "string", "enum": ["vegetarian options", "vegan", "halal", "gluten-free"]},
                                         "source_ids": {"type": "array", "items": {"type": "integer"}}},
                          "required": ["label", "source_ids"]},
            },
            "experience": {
                "type": "array",
                "items": {"type": "object",
                          "properties": {"tag": {"type": "string", "enum": ["cozy", "date night", "quick bite", "work-friendly", "lively"]},
                                         "source_ids": {"type": "array", "items": {"type": "integer"}}},
                          "required": ["tag", "source_ids"]},
            },
            "coverage": {"type": "string", "enum": ["rich", "some", "thin", "none"]},
            "relevant_source_ids": {"type": "array", "items": {"type": "integer"}},
        },
        "required": ["hook", "story", "must_order", "local_tip", "chicago_only",
                     "locals_vs_critics", "status", "price_hint", "family_owned", "dietary", "experience",
                     "coverage", "relevant_source_ids"],
    },
}


def build_card(place: dict, sources: list[dict]) -> dict:
    place_info = {k: place.get(k) for k in ["name", "kind", "cuisine", "address", "website", "opening_hours"]}
    prompt = (
        f"Today is {time.strftime('%Y-%m-%d')}.\n\nPLACE:\n{json.dumps(place_info, indent=2)}\n\n"
        f"SOURCES:\n" + "\n\n".join(
            f"[{s['id']}] ({s['kind']}) {s['title']}\n{s['url']}\n"
            f"{'Published: ' + s['published'] + chr(10) if s['published'] else ''}{s['content']}"
            for s in sources
        ) if sources else f"PLACE:\n{json.dumps(place_info)}\n\nSOURCES: none found."
    )
    card = ask_json(SYSTEM, prompt, CARD_TOOL["input_schema"], effort="medium")
    return ground(card, sources)


def ground(card: dict, sources: list[dict]) -> dict:
    """Enforce the promise in code: a claim without a real source id is removed."""
    by_id = {s["id"]: s for s in sources}

    def valid(section: dict) -> list[int]:
        section["source_ids"] = [i for i in section.get("source_ids", []) if i in by_id]
        return section["source_ids"]

    card["story"] = [s for s in card.get("story", []) if valid(s)]
    if not valid(card["must_order"]):
        card["must_order"].update(dish="", why="")
    if not valid(card["local_tip"]):
        card["local_tip"]["text"] = ""
    ids = valid(card["status"])
    unproven_closure = card["status"]["value"] == "closed" and not any(
        CLOSED_WORDS.search(f"{by_id[i]['title']} {by_id[i].get('content', '')}") for i in ids)
    if not ids or unproven_closure:
        card["status"].update(value="unknown", evidence="Not confirmed either way. Check before you go.", source_ids=[])

    if not valid(card["price_hint"]):
        card["price_hint"]["value"] = ""
    if not valid(card["family_owned"]):
        card["family_owned"].update(value="unknown", evidence="")
    card["dietary"] = [d for d in card.get("dietary", []) if valid(d)]
    card["experience"] = [e for e in card.get("experience", []) if valid(e)]

    used = {i for i in card.get("relevant_source_ids", []) if i in by_id and by_id[i]["kind"] != "web"}
    for section in [card["must_order"], card["local_tip"], card["status"], card["price_hint"],
                    card["family_owned"], *card["story"], *card["dietary"], *card["experience"]]:
        used.update(section["source_ids"])
    meter = card["locals_vs_critics"]
    for side, kind in (("locals", "local"), ("critics", "critic")):
        if not any(by_id[i]["kind"] == kind for i in used):
            meter[side] = "unknown"
    if not used:
        card.update(hook="", coverage="none")
        card["chicago_only"] = {"value": False, "why": ""}
        meter["summary"] = "Nothing written about this place turned up."
    card["sources"] = [{k: by_id[i][k] for k in ["id", "url", "title", "kind", "published"]} for i in sorted(used)]
    # Computed here, not by the model: liked by diners, at most one press page about it.
    press = sum(1 for x in card["sources"] if x["kind"] == "critic")
    card["under_the_radar"] = (press <= 1 and meter["locals"] in ("love", "like")
                               and card["status"]["value"] != "closed")
    return card


# ---------- 3. Cache + public entry point ----------

def _cache_path(place_id: str) -> Path:
    return CACHE_DIR / (re.sub(r"[^a-zA-Z0-9_-]", "_", place_id) + ".json")


def get_card(place: dict, refresh: bool = False) -> dict:
    path = _cache_path(place["id"])
    if path.exists() and not refresh:
        return json.loads(path.read_text())
    sources = gather_sources(place)
    card = build_card(place, sources)
    card["place"] = place
    card["generated_at"] = time.strftime("%Y-%m-%d %H:%M")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(card, indent=2))
    return card
