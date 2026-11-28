#!/usr/bin/env python3
"""
Check a Python file for hardcoded physics/cost constants that should be
in ConfigParameter. Used as a PostToolUse hook.
"""

import re
import sys

SUSPECT_PATTERNS = [
    (r"\b0\.389\b", 'emission factor NL (use config["kpi"]["emission_factor"]["NL"])'),
    (
        r"\b900\.0\b",
        'solar CAPEX (use config["costs"]["capex_eur_per_kw"]["solar_pv"])',
    ),
    (
        r"\b400\.0\b",
        'battery CAPEX (use config["costs"]["capex_eur_per_kw"]["battery"])',
    ),
    (
        r"\b950\.0\b",
        'solar yield kWh/kWp (use config["sizing"]["solar_yield_kwh_kwp"])',
    ),
    (
        r"\b8760\b",
        "hours per year (use HOURS_PER_YEAR constant or "
        'config["constants"]["hours_per_year"])',
    ),
    (r"_COUNTRY_COORDS\s*=\s*\{", "_COUNTRY_COORDS dict (use geo config params)"),
]


def check_file(path: str) -> list[str]:
    warnings = []
    try:
        with open(path) as f:
            content = f.read()
        for pattern, message in SUSPECT_PATTERNS:
            if re.search(pattern, content):
                warnings.append(f"  Possible hardcoded constant: {message}")
    except OSError:
        pass
    return warnings


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(0)
    path = sys.argv[1]
    warnings = check_file(path)
    if warnings:
        print(f"\n⚠️  Hardcoded parameter check: {path}")
        for w in warnings:
            print(w)
        print("  Consider using ConfigParameter instead.\n")
