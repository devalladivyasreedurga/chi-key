# Chicago Side Quest ✶

The local friend you don't have yet. Find independent spots near you, the story behind each one,
and exactly what to order, with every claim linked to a source.

## Run it (from the repo root)

```bash
uv add fastapi uvicorn httpx          # once
uv run uvicorn app:app --app-dir sidequest --reload
# open http://localhost:8000
```

Needs `ANTHROPIC_API_KEY` and `TAVILY_API_KEY` in `.env`, same as the starter.

**Before the demo**, pre-build the cards so it loads instantly:

```bash
uv run sidequest/precompute.py pilsen          # or a preset: loop, west-loop, chinatown, logan-square, andersonville
uv run sidequest/precompute.py 41.88 -87.64    # or any lat/lon (use the venue's)
```

In the app: pick a neighborhood, click **Use my location**, or right-click the map to start anywhere.

## How it works

| Step | File | What happens |
|---|---|---|
| Nearby | `places.py` | OpenStreetMap (Overpass, free) finds cafés, restaurants, bakeries in ~10 min walk. Chains (OSM `brand` tag) are dropped. |
| Gather | `lore.py` | 3 parallel Tavily searches per spot: **press** (Eater, Reader, Block Club, Tribune, Infatuation…), **diners** (Yelp, Tripadvisor; Tavily returns no Reddit pages), **status** (closed/moving, past year). |
| Card | `lore.py` | Claude builds a structured card from those sources only: hook, lore, must-order, tip, Chicago-only flag, diners-vs-critics, still-open. Every fact cites a source id; same-name places elsewhere are thrown out (Entity pattern). Cached in `sidequest/data/cards/`. |
| Quest | `lore.py` | "45 min, vegetarian" → Claude picks 2-3 open stops and orders them; route drawn on the map. |
| Follow | `monitor.py` | Monitor pattern: saves a baseline of URLs for the spot's searches; 🔔 re-runs them (past week) and alerts only on new pages, summarized by Claude (closing = urgent). |

## Tavily skills used
Search (all lore), Entity (resolve the exact place, reject same-name businesses), Monitor (follow a spot),
Research-style synthesis with citations (the card). Add List for "must-try dishes in Pilsen" if time allows.

## If something breaks
- **Overpass is slow/down**: the public mirrors fail at random, so it tries four of them twice. Spot lists are cached in
  `sidequest/data/nearby/` (delete a file to re-query).
- **A card looks wrong**: click ↻ Refresh lore, or delete its JSON in `sidequest/data/cards/`.
- **Model ID error**: change `MODEL` in `lore.py` (`claude-sonnet-5-5` or `claude-opus-5-5`).
