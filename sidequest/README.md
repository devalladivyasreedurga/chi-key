# ChiKey ✶ Your key to Chicago's hidden family-run spots

**Healthier People. Thriving Family Businesses. Stronger Communities.**

**Problem.** Chicago's well-regarded but lesser-known independent, family-owned restaurants and cafés
struggle to get new customers, and Chicagoans miss great food and community experiences nearby.

**Solution.** Tell ChiKey what you're in the mood for. It finds independent spots and events that fit
your diet, budget and the experience you want, shows where it read about each one, takes you there on the
map, and tells you the story behind the food places and what to order.

## Run it (from the repo root)

```bash
uv sync                                                   # once
uv run sidequest/precompute.py pilsen                     # optional: pre-build lore cards
uv run uvicorn app:app --app-dir sidequest --reload
# open http://localhost:8000
```

Needs `ANTHROPIC_API_KEY` and `TAVILY_API_KEY` in `.env`, same as the starter.

## What you can do

- **Home**: ask in the search bar, or tap a category (Eat & Drink, Shop Local, Arts & Culture, Outdoors &
  Parks, Hidden Gems, Events Today). Answers arrive as a chat with cited picks and follow-ups.
- **Discover Near Me**: the map, with independent cafés, restaurants and bakeries about 10 minutes away,
  plus a dish passport. Uses your location, or Pilsen if you don't share it.
- **Surprise Me**: three lesser-known finds of different kinds.
- **My Adventure**: a timed itinerary of 3 to 5 stops, drawn as a route on the map.
- **Location**: yours by default when you allow it, or pick a neighborhood.
- **Story card** (tap a row to read it): click a pick or pin for the story, must order, price, dietary, vibe, family-owned,
  diners vs. critics and a "still open?" check. **Take me there** opens directions.
- **Your profile** (☰ menu): dietary needs, budget and experience, saved in your browser. Matching spots
  rank higher and show a "Matches you" badge.

## How it works

| Step | File | What happens |
|---|---|---|
| Chat | `chat.py` | Claude turns the conversation into a search, 3 parallel Tavily searches run, Claude picks places or events (up to 3, or 5 for an adventure) named in those results, and OpenStreetMap (Nominatim) puts them on the map. |
| Nearby | `places.py` | OpenStreetMap (Overpass) finds food and coffee spots. Chains are dropped. Results are cached. |
| Lore | `lore.py` | 3 Tavily searches per spot (**press**, **diners** on Yelp and Tripadvisor, **status**), then Claude writes a structured card from those sources only. Cached in `sidequest/data/cards/`. |

## Grounding rules (enforced in code)

- A story fact, dish, tip, price, dietary tag, vibe tag or family-owned claim without a real source id is removed.
- A chat pick is dropped unless a cited source names it.
- A place is only marked closed if a cited source says so in words.
- **Under the radar** = liked by diners with at most one press page.

The checks confirm that each claim points to a real source, not that the source says exactly that, so
click through before relying on one.

## If something breaks

- **A card looks wrong**: click ↻ Refresh lore, or delete its JSON in `sidequest/data/cards/`.
- **Overpass is slow or down**: it retries four public mirrors. Delete files in `sidequest/data/nearby/` to re-query.
- **A pick has no map pin**: OpenStreetMap doesn't know that branch. **Take me there** still searches by name.
