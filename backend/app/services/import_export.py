"""CSV/JSON import and export for buildings and assets."""

import csv
from io import StringIO


def export_assets_csv(assets: list[dict[str, object]]) -> str:
    """Export assets to CSV string."""
    if not assets:
        return "name,asset_type,capacity_kw,efficiency\n"
    output = StringIO()
    writer = csv.DictWriter(
        output, fieldnames=["name", "asset_type", "capacity_kw", "efficiency"]
    )
    writer.writeheader()
    for a in assets:
        writer.writerow(
            {
                "name": a.get("name", ""),
                "asset_type": a.get("asset_type", ""),
                "capacity_kw": a.get("capacity_kw", 0),
                "efficiency": a.get("efficiency", ""),
            }
        )
    return output.getvalue()


def export_buildings_csv(buildings: list[dict[str, object]]) -> str:
    """Export buildings to CSV string."""
    if not buildings:
        return "name,building_type,floor_area_m2,construction_year\n"
    output = StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=["name", "building_type", "floor_area_m2", "construction_year"],
    )
    writer.writeheader()
    for b in buildings:
        writer.writerow(
            {
                "name": b.get("name", ""),
                "building_type": b.get("building_type", ""),
                "floor_area_m2": b.get("floor_area_m2", 0),
                "construction_year": b.get("construction_year", ""),
            }
        )
    return output.getvalue()


def parse_assets_csv(csv_content: str) -> list[dict[str, object]]:
    """Parse CSV content into list of asset dicts. Returns list of parsed rows."""
    reader = csv.DictReader(StringIO(csv_content))
    rows: list[dict[str, object]] = []
    for row in reader:
        rows.append(
            {
                "name": row.get("name", "").strip(),
                "asset_type": row.get("asset_type", "").strip(),
                "capacity_kw": float(row.get("capacity_kw") or 0),
            }
        )
    return [r for r in rows if r["name"] and r["asset_type"]]
