"""Print the SPEC 0c result table from config/properties.yaml (no API calls).

Every property that started with `handle: null` is either FOUND (handle_source: found_by_claude, with
how it was confirmed in `notes`) or MISSING (still null, with why in `notes`).
"""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    props = yaml.safe_load((ROOT / "config" / "properties.yaml").read_text())["properties"]
    rows = [p for p in props if p.get("handle_source") == "found_by_claude" or not p.get("handle")]
    print(f"{'property':<58} {'result':<8} {'handle':<20} how confirmed / why still missing")
    for p in rows:
        found = bool(p.get("handle"))
        print(f"{p['name'][:58]:<58} {'FOUND' if found else 'MISSING':<8} {p.get('handle') or '-':<20} {p.get('notes', '')}")
    n_found = sum(1 for p in rows if p.get("handle"))
    print(f"\n{len(rows)} properties had no handle: {n_found} found, {len(rows) - n_found} still missing")


if __name__ == "__main__":
    main()
