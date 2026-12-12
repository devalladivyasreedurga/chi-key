"""Pre-build lore cards for your demo spot so the live demo is instant.

    uv run sidequest/precompute.py pilsen
    uv run sidequest/precompute.py 41.8579 -87.6593
    uv run sidequest/precompute.py pilsen --refresh
"""

from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

sys.path.insert(0, str(Path(__file__).parent))
load_dotenv(find_dotenv())

import lore  # noqa: E402
import places  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("where", nargs="+", help=f"preset ({', '.join(places.PRESETS)}) or LAT LON")
    ap.add_argument("--radius", type=int, default=800)
    ap.add_argument("--limit", type=int, default=12)
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()

    if len(args.where) == 2:
        lat, lon = map(float, args.where)
    else:
        _, lat, lon = places.PRESETS[args.where[0]]

    spots = places.nearby(lat, lon, args.radius, args.limit)
    print(f"Found {len(spots)} independent spots. Building cards…")

    def build(p):
        try:
            c = lore.get_card(p, refresh=args.refresh)
            return f"✓ {p['name']:<35} {c['coverage']:<5} {c['status']['value']:<8} {c['must_order']['dish']}"
        except Exception as exc:
            return f"✗ {p['name']}: {exc}"

    with ThreadPoolExecutor(max_workers=3) as pool:
        for line in pool.map(build, spots):
            print(line)


if __name__ == "__main__":
    main()
