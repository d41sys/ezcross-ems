"""Demand and PV of a run of the whole site: the site's own uploads."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np

from app.models.environment import Environment
from app.services.csv_parser import (
    CSVParseResult,
    parse_demand_csv,
    parse_pv_generation_csv,
)
from app.services.environment_file_storage import read_environment_input_file

DEMO_ACCOUNT_EMAIL = "demo@digires.eu"
# Measured profiles of the demo site. Not part of the repository, so a server may not have them.
SAMPLE_DIR = Path(__file__).resolve().parents[3] / "fixtures" / "real_milp"

HOURS_PER_YEAR = 8760
_LEAP_DAY_HOURS = 24


@dataclass(frozen=True, slots=True)
class SiteProfile:
    """One hourly series of a run and where it came from."""

    values: np.ndarray
    source: Literal["upload", "sample", "building", "none"]
    file_name: str | None = None

    def describe(self) -> dict[str, str]:
        """The entry stored with the run's result."""
        described = {"source": str(self.source)}
        if self.file_name is not None:
            described["file"] = self.file_name
        return described


def _full_year(parsed: CSVParseResult, file_name: str) -> np.ndarray:
    rows_per_hour = 60 // parsed.resolution_minutes
    expected = HOURS_PER_YEAR * rows_per_hour
    if not expected <= parsed.row_count <= expected + _LEAP_DAY_HOURS * rows_per_hour:
        raise ValueError(
            f"{file_name} has {parsed.row_count} rows; a run needs one full year:"
            f" {HOURS_PER_YEAR} hourly or {HOURS_PER_YEAR * 4} quarter-hourly values"
        )
    return np.asarray(parsed.values, dtype=float)


def _names_sample(environment: Environment, asset_key: str, sample_file: str) -> bool:
    """Whether the seeded metadata of a demo site still names the sample file."""
    metadata = environment.metadata_
    asset_files = metadata.get("asset_files") if isinstance(metadata, dict) else None
    entry = asset_files.get(asset_key) if isinstance(asset_files, dict) else None
    return isinstance(entry, dict) and entry.get("name") == sample_file


def _load(
    environment: Environment,
    *,
    category: Literal["demand", "production"],
    asset_key: str,
    sample_file: str,
    parse: Callable[[bytes], CSVParseResult],
    is_demo_account: bool,
) -> SiteProfile | None:
    stored = read_environment_input_file(environment, category)
    if stored is not None:
        return SiteProfile(
            _full_year(parse(stored.content), stored.name), "upload", stored.name
        )
    if is_demo_account and _names_sample(environment, asset_key, sample_file):
        try:
            content = (SAMPLE_DIR / sample_file).read_bytes()
        except FileNotFoundError:
            raise ValueError(
                f"The sample file {sample_file} of the demo site is not on this server;"
                " upload your own file or run one building"
            ) from None
        return SiteProfile(
            _full_year(parse(content), sample_file), "sample", sample_file
        )
    return None


def load_site_profiles(
    environment: Environment, *, is_demo_account: bool
) -> tuple[SiteProfile, SiteProfile]:
    """Demand and PV of the whole site.

    A site without a PV file has no PV. Without a demand file there is nothing to run.
    """
    demand = _load(
        environment,
        category="demand",
        asset_key="electricity_demand_csv",
        sample_file="demand_kw.csv",
        parse=parse_demand_csv,
        is_demo_account=is_demo_account,
    )
    if demand is None:
        raise ValueError(
            "This site has no demand file; upload one, or run a single building"
        )
    pv = _load(
        environment,
        category="production",
        asset_key="pv_generation_csv",
        sample_file="pv_kw.csv",
        parse=parse_pv_generation_csv,
        is_demo_account=is_demo_account,
    )
    return demand, pv or SiteProfile(np.zeros(HOURS_PER_YEAR), "none")
