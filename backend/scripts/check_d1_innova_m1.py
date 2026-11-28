"""Design check D1: an agent-run Innova M1 forecast for January 2025 reproduces Korea's reference.

Reads the hourly forecasts of one finished ``innova_m1_tide`` run (``results.forecastRows``) and checks
them against ``gate_safe_warm_w_s{42..46}.parquet`` in the ioe-digires reference directory
(``--reference-dir``, default ``$IOE_DIGIRES_DIR/tools/site-api-sim/data/innova_m1/reference``; Korea's
gate-safe, warm-start M1 forecasts; mix = mean of ECMWF 18Z D-2 and ICON 48 h):

1. day-D MAE of the app forecast and of Nominatie against realisatie, and the run's Nominatie delta with
   its block-bootstrap CI (``effective_config.baseline``);
2. per hour, the app forecast against the reference of the run's seed (default 43): mean/max |diff|;
3. the seed noise: the same reference seeds against each other (per-hour |diff|, MAE spread).

PASS when the mean per-hour |app - reference| is within ``--tolerance`` (0.08 kWh, the bound ioe-digires
reports for seeds 43-46: same checkpoint, same inputs, different libraries). Exit code 0 = PASS, 1 = FAIL.

Usage (run the task first, e.g. through the API or the agent harness):

    python scripts/check_d1_innova_m1.py --experiment-id 123 \
        --api-url http://localhost:8010/api/v1 --email demo@digires.eu --password demo1234
    python scripts/check_d1_innova_m1.py --results-file results.json   # the run's results JSON
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any

import pandas as pd
from ezcross_engine.forecasting.innova_m1_data import InnovaM1Paths

SEEDS = (42, 43, 44, 45, 46)
DEFAULT_TOLERANCE_KWH = 0.08


def _request(url: str, *, token: str | None = None, body: dict | None = None) -> Any:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as response:  # noqa: S310
        return json.load(response)


def fetch_results(api_url: str, experiment_id: int, email: str, password: str) -> dict:
    login = _request(
        f"{api_url}/auth/login", body={"email": email, "password": password}
    )
    return _request(
        f"{api_url}/experiments/{experiment_id}/results", token=login["access_token"]
    )


def reference_mix(directory: Path, seed: int) -> pd.Series:
    frame = pd.read_parquet(directory / f"gate_safe_warm_w_s{seed}.parquet")
    return (frame["d1_ec18"] + frame["d1_d2icon"]) / 2


def run_hours(results: dict, start: str, end: str) -> pd.DataFrame:
    """The run's day-D hours (index UTC, naive) between the local delivery days ``start``..``end``."""
    rows = pd.DataFrame(results["forecastRows"])
    local = pd.to_datetime(rows["timestamp"], utc=True).dt.tz_convert(
        "Europe/Amsterdam"
    )
    rows.index = local.dt.tz_convert("UTC").dt.tz_localize(None)
    days = local.dt.tz_localize(None).dt.floor("D")
    in_window = ((days >= pd.Timestamp(start)) & (days <= pd.Timestamp(end))).to_numpy()
    selected = rows[in_window]
    expected_days = (pd.Timestamp(end) - pd.Timestamp(start)).days + 1
    if selected["forecasted"].isna().any() or len(selected) < expected_days * 23:
        raise SystemExit(
            f"FAIL: run has {len(selected)} hours for {start}..{end}, expected about "
            f"{expected_days * 24} (was the task created for the whole month?)"
        )
    return selected


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--experiment-id", type=int)
    parser.add_argument("--api-url", default="http://localhost:8010/api/v1")
    parser.add_argument("--email", default="demo@digires.eu")
    parser.add_argument("--password", default=os.environ.get("D1_PASSWORD", "demo1234"))
    parser.add_argument("--results-file", type=Path)
    parser.add_argument("--start", default="2025-01-01")
    parser.add_argument("--end", default="2025-01-31")
    parser.add_argument("--reference-seed", type=int)
    parser.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE_KWH)
    parser.add_argument(
        "--reference-dir",
        type=Path,
        default=InnovaM1Paths.from_ioe_dir().reference,
    )
    args = parser.parse_args()

    if args.results_file:
        results = json.loads(args.results_file.read_text())
    elif args.experiment_id:
        results = fetch_results(
            args.api_url.rstrip("/"), args.experiment_id, args.email, args.password
        )
    else:
        parser.error("give --experiment-id or --results-file")

    effective = results.get("effective_config") or {}
    seed = args.reference_seed or int(
        (effective.get("model_params") or {}).get("seed") or 43
    )
    hours = run_hours(results, args.start, args.end)
    actual = hours["actual"].astype(float)
    app = hours["forecasted"].astype(float)
    nominatie = hours["baseline"].astype(float)
    mae_app = float((app - actual).abs().mean())
    mae_nom = float((nominatie - actual).abs().mean())
    baseline = effective.get("baseline") or results.get("baselineComparison") or {}

    references = {
        s: reference_mix(args.reference_dir, s).reindex(hours.index) for s in SEEDS
    }
    if references[seed].isna().any():
        raise SystemExit(
            f"FAIL: reference seed {seed} misses hours of {args.start}..{args.end}"
        )
    diff = (app - references[seed]).abs()
    spread = {s: float((references[s] - actual).abs().mean()) for s in SEEDS}
    cross = {
        s: float((references[s] - references[seed]).abs().mean())
        for s in SEEDS
        if s != seed
    }

    protocol = results.get("protocol") or {}
    print(f"run: {protocol.get('model', '?')}")
    print(
        f"     checkpoint {protocol.get('checkpoint', '?')}, weather {protocol.get('weather_source', '?')}"
        f" ({protocol.get('weather_source_label', '?')})"
    )
    print(
        f"window: {args.start}..{args.end}, {len(hours)} hours (day D, issued 09:00 D-1)"
    )
    print(f"MAE app        {mae_app:10.2f} kWh")
    print(f"MAE Nominatie  {mae_nom:10.2f} kWh")
    if baseline:
        low, high = baseline["mae_delta_ci95"]
        print(
            f"Nominatie delta (app - Nominatie) {baseline['mae_delta']:+.2f} kWh, "
            f"95% block-bootstrap CI [{low:+.2f}, {high:+.2f}], significant={baseline['significant']}, "
            f"{baseline['rows']} rows"
        )
    else:
        print("Nominatie delta: run has no baseline comparison")
    print(f"per hour vs reference s{seed} (mix of d1_ec18, d1_d2icon):")
    print(
        f"  mean |app - ref| {diff.mean():.4f} kWh   max {diff.max():.4f} kWh   hours > tol {int((diff > args.tolerance).sum())}"
    )
    worst = diff.nlargest(3)
    print(
        "  worst: "
        + ", ".join(f"{t:%Y-%m-%d %H:00}Z {v:.3f}" for t, v in worst.items())
    )
    print("seed noise (references against realisatie, same hours):")
    print("  MAE " + "  ".join(f"s{s} {v:.1f}" for s, v in spread.items()))
    print(
        f"  MAE spread (max - min) {max(spread.values()) - min(spread.values()):.1f} kWh; "
        f"app MAE within [{min(spread.values()):.1f}, {max(spread.values()):.1f}]: "
        f"{min(spread.values()) <= mae_app <= max(spread.values())}"
    )
    print(
        f"  per-hour mean |s - s{seed}| "
        + "  ".join(f"s{s} {v:.1f}" for s, v in cross.items())
        + " kWh (different training seeds, not the reproduction bound)"
    )
    passed = float(diff.mean()) <= args.tolerance
    print(
        f"D1 {'PASS' if passed else 'FAIL'}: mean per-hour |app - s{seed}| {diff.mean():.4f} kWh "
        f"{'<=' if passed else '>'} {args.tolerance} kWh (README bound for seeds 43-46)"
    )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
