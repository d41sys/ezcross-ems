"""EU EPBD (EU) 2024/1275 & Smart Readiness Indicator (SRI) Compliance Engine.

Pure standard-library calculation module implementing:
1. Official EU Delegated Regulation (EU) 2020/2155 Smart Readiness Indicator (SRI)
   9-domain x 7-impact weighted triage methodology (Method A simplified 27-service
   catalogue and Method B detailed 54-service catalogue), 3 key functionality
   pillars weighted 1/3 each (Annex V), and European climate-zone / building-type
   domain weighting presets (NL, BE, SE, and wider EU).
2. EU Directive (EU) 2024/1275 (EPBD Recast) compliance screening across:
   - Art. 13: Building Automation and Control Systems (BACS) (>290 kW / >70 kW)
   - Art. 10: Solar-ready design and staged solar installation thresholds
   - Art. 14: EV recharging points, pre-cabling, and ducting requirements
   - Art. 11: Zero-Emission Building (ZEB) operational fossil CO2 and primary
     energy thresholds (>=10% below national NZEB thresholds)
3. Marginal-SRI-per-EUR retrofit upgrade prioritization with exact branch-and-bound
   0-1 subset optimization (<=24 packages) and greedy-with-best-singleton fallback.

All public functions are pure, deterministic, side-effect free (no DB or I/O),
preserve caller immutability, use ``math.fsum`` for all summations, and follow
a dict-in / dict-out contract.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final, Literal, TypedDict

# ---------------------------------------------------------------------------
# Official EU 2020/2155 SRI Taxonomy & Constants
# ---------------------------------------------------------------------------

SriDomain = Literal[
    "heating",
    "dhw",
    "cooling",
    "ventilation",
    "lighting",
    "dynamic_envelope",
    "electricity",
    "ev_charging",
    "monitoring_control",
]

SriImpactCriterion = Literal[
    "energy_efficiency",
    "maintenance_fault_prediction",
    "comfort",
    "convenience",
    "health_wellbeing",
    "information_to_occupants",
    "energy_flexibility_storage",
]

SriPillar = Literal[
    "energy_performance_operation",
    "response_to_occupant_needs",
    "energy_flexibility",
]

SriMethod = Literal["A", "B"]
SriClass = Literal["A", "B", "C", "D", "E", "F", "G"]
BuildingType = Literal["residential", "non_residential"]
ClimateZone = Literal[
    "western_europe",
    "northern_europe",
    "central_europe",
    "southern_europe",
    "eastern_europe",
]
BuildingCategory = Literal[
    "new_public_non_residential",
    "new_non_residential",
    "existing_public_non_residential",
    "existing_non_residential",
    "major_renovation_non_residential",
    "new_residential",
    "existing_residential",
    "major_renovation_residential",
]
ComplianceStatus = Literal["compliant", "non_compliant", "upcoming", "exempt"]
OptimizerMethod = Literal[
    "exact_branch_and_bound",
    "greedy_with_best_singleton",
    "ranking_only",
]

SRI_DOMAINS: Final[tuple[SriDomain, ...]] = (
    "heating",
    "dhw",
    "cooling",
    "ventilation",
    "lighting",
    "dynamic_envelope",
    "electricity",
    "ev_charging",
    "monitoring_control",
)

SRI_IMPACT_CRITERIA: Final[tuple[SriImpactCriterion, ...]] = (
    "energy_efficiency",
    "maintenance_fault_prediction",
    "comfort",
    "convenience",
    "health_wellbeing",
    "information_to_occupants",
    "energy_flexibility_storage",
)

SRI_PILLARS: Final[tuple[SriPillar, ...]] = (
    "energy_performance_operation",
    "response_to_occupant_needs",
    "energy_flexibility",
)

BUILDING_TYPES: Final[tuple[BuildingType, ...]] = (
    "residential",
    "non_residential",
)

CLIMATE_ZONES: Final[tuple[ClimateZone, ...]] = (
    "western_europe",
    "northern_europe",
    "central_europe",
    "southern_europe",
    "eastern_europe",
)

BUILDING_CATEGORIES: Final[tuple[BuildingCategory, ...]] = (
    "new_public_non_residential",
    "new_non_residential",
    "existing_public_non_residential",
    "existing_non_residential",
    "major_renovation_non_residential",
    "new_residential",
    "existing_residential",
    "major_renovation_residential",
)

_NON_RESIDENTIAL_CATEGORIES: Final[frozenset[BuildingCategory]] = frozenset(
    {
        "new_public_non_residential",
        "new_non_residential",
        "existing_public_non_residential",
        "existing_non_residential",
        "major_renovation_non_residential",
    }
)

_NEW_BUILDING_CATEGORIES: Final[frozenset[BuildingCategory]] = frozenset(
    {
        "new_public_non_residential",
        "new_non_residential",
        "new_residential",
    }
)

# Annex V of Delegated Regulation (EU) 2020/2155: each pillar carries 1/3 weight.
SRI_PILLAR_CRITERIA_WEIGHTS: Final[
    Mapping[SriPillar, Mapping[SriImpactCriterion, float]]
] = MappingProxyType(
    {
        "energy_performance_operation": MappingProxyType(
            {
                "energy_efficiency": 0.50,
                "maintenance_fault_prediction": 0.50,
            }
        ),
        "response_to_occupant_needs": MappingProxyType(
            {
                "comfort": 0.25,
                "convenience": 0.25,
                "health_wellbeing": 0.25,
                "information_to_occupants": 0.25,
            }
        ),
        "energy_flexibility": MappingProxyType(
            {
                "energy_flexibility_storage": 1.00,
            }
        ),
    }
)

SRI_CLASS_THRESHOLDS: Final[tuple[tuple[float, SriClass], ...]] = (
    (90.0, "A"),
    (80.0, "B"),
    (65.0, "C"),
    (50.0, "D"),
    (35.0, "E"),
    (20.0, "F"),
    (0.0, "G"),
)

COUNTRY_CLIMATE_ZONE: Final[Mapping[str, ClimateZone]] = MappingProxyType(
    {
        "NL": "western_europe",
        "BE": "western_europe",
        "FR": "western_europe",
        "LU": "western_europe",
        "IE": "western_europe",
        "UK": "western_europe",
        "SE": "northern_europe",
        "FI": "northern_europe",
        "DK": "northern_europe",
        "NO": "northern_europe",
        "EE": "northern_europe",
        "LV": "northern_europe",
        "LT": "northern_europe",
        "DE": "central_europe",
        "AT": "central_europe",
        "CH": "central_europe",
        "CZ": "central_europe",
        "SK": "central_europe",
        "HU": "central_europe",
        "ES": "southern_europe",
        "IT": "southern_europe",
        "PT": "southern_europe",
        "GR": "southern_europe",
        "CY": "southern_europe",
        "MT": "southern_europe",
        "HR": "southern_europe",
        "PL": "eastern_europe",
        "RO": "eastern_europe",
        "BG": "eastern_europe",
        "SI": "eastern_europe",
        "EU_DEFAULT": "western_europe",
    }
)

# National NZEB primary energy benchmarks (kWh_pe / m2 / yr); ZEB <= 0.90 * NZEB
# per Art. 11(2) of Directive (EU) 2024/1275.
_NZEB_PRIMARY_ENERGY_KWH_M2_YR: Final[Mapping[str, Mapping[BuildingType, float]]] = (
    MappingProxyType(
        {
            "NL": MappingProxyType({"residential": 50.0, "non_residential": 60.0}),
            "BE": MappingProxyType({"residential": 55.0, "non_residential": 75.0}),
            "SE": MappingProxyType({"residential": 75.0, "non_residential": 70.0}),
            "DE": MappingProxyType({"residential": 55.0, "non_residential": 75.0}),
            "FR": MappingProxyType({"residential": 65.0, "non_residential": 80.0}),
            "ES": MappingProxyType({"residential": 60.0, "non_residential": 80.0}),
            "IT": MappingProxyType({"residential": 65.0, "non_residential": 85.0}),
            "PL": MappingProxyType({"residential": 70.0, "non_residential": 90.0}),
            "EU_DEFAULT": MappingProxyType(
                {"residential": 65.0, "non_residential": 85.0}
            ),
        }
    )
)

_ZEB_REDUCTION_FACTOR: Final[float] = 0.90  # At least 10% below NZEB threshold
_BACS_IMMEDIATE_KW_THRESHOLD: Final[float] = 290.0
_BACS_IMMEDIATE_DEADLINE_YEAR: Final[int] = 2025
_BACS_MEDIUM_KW_THRESHOLD: Final[float] = 70.0
_BACS_MEDIUM_DEADLINE_YEAR: Final[int] = 2029
_EXACT_KNAPSACK_MAX_PACKAGES: Final[int] = 24
_TIE_TOL_SRI: Final[float] = 1e-12
_TIE_TOL_COST: Final[float] = 1e-9


# ---------------------------------------------------------------------------
# Typed Output Contracts (plain dicts at runtime)
# ---------------------------------------------------------------------------


class SriServiceResultDict(TypedDict):
    service_id: str
    domain: SriDomain
    name: str
    applicable: bool
    level: int
    max_level: int
    impact_scores: dict[SriImpactCriterion, int]
    max_impact_scores: dict[SriImpactCriterion, int]


class SriScoreResult(TypedDict):
    method: SriMethod
    country: str
    climate_zone: ClimateZone
    building_type: BuildingType
    sri_pct: float
    sri_class: SriClass
    pillar_scores_pct: dict[SriPillar, float | None]
    impact_scores_pct: dict[SriImpactCriterion, float | None]
    domain_scores_pct: dict[SriDomain, float | None]
    domain_impact_scores_pct: dict[SriDomain, dict[SriImpactCriterion, float | None]]
    normalized_weights: dict[SriImpactCriterion, dict[SriDomain, float]]
    applicable_domains: list[SriDomain]
    excluded_domains: list[SriDomain]
    applicable_service_count: int
    total_catalogue_service_count: int
    services: dict[str, SriServiceResultDict]


class EpbdGapDict(TypedDict):
    article: str
    gate: str
    severity: Literal["mandatory_now", "upcoming"]
    deadline_year: int | None
    message: str
    remediation: str


class BacsComplianceDict(TypedDict):
    article: str
    status: ComplianceStatus
    obligation_active: bool
    deadline_year: int | None
    compliant_now: bool
    compliant_at_deadline: bool
    hvac_rated_output_kw: float
    applicable_threshold_kw: float | None
    has_bacs: bool
    has_automatic_hydronic_balancing: bool
    sri_assessment_mandatory: bool


class SolarComplianceDict(TypedDict):
    article: str
    status: ComplianceStatus
    obligation_active: bool
    deadline_year: int | None
    compliant_now: bool
    compliant_at_deadline: bool
    useful_floor_area_m2: float
    applicable_area_threshold_m2: float | None
    solar_ready_required: bool
    is_solar_ready: bool
    solar_installation_required: bool
    has_solar_installation: bool
    installed_solar_kwp: float


class EvComplianceDict(TypedDict):
    article: str
    status: ComplianceStatus
    obligation_active: bool
    deadline_year: int | None
    compliant_now: bool
    compliant_at_deadline: bool
    parking_spaces: int
    ev_charging_points: int
    min_charging_points_required: int
    ev_pre_cabled_spaces: int
    min_pre_cabled_spaces_required: int
    ev_ducting_or_precabled_spaces: int
    min_ducting_spaces_required: int
    alternative_ducting_satisfies_rule: bool


class ZebComplianceDict(TypedDict):
    article: str
    status: ComplianceStatus
    obligation_active: bool
    deadline_year: int | None
    compliant_now: bool
    compliant_at_deadline: bool
    on_site_fossil_co2_kg_per_m2_yr: float
    zero_onsite_fossil_co2: bool
    total_primary_energy_kwh_per_m2_yr: float
    nzeb_primary_energy_threshold_kwh_per_m2_yr: float | None
    zeb_primary_energy_threshold_kwh_per_m2_yr: float
    primary_energy_within_limit: bool
    primary_energy_excess_kwh_per_m2_yr: float
    is_zeb_compliant: bool


class EpbdComplianceResult(TypedDict):
    country: str
    building_category: BuildingCategory
    building_type: BuildingType
    assessment_year: int
    overall_compliant: bool
    all_deadlines_met: bool
    bacs: BacsComplianceDict
    solar: SolarComplianceDict
    ev_charging: EvComplianceDict
    zeb: ZebComplianceDict
    compliance_gaps: list[EpbdGapDict]
    remediation_actions: list[str]


class RetrofitPackageEvaluationDict(TypedDict):
    package_id: str
    name: str
    capex_eur: float
    annual_energy_savings_eur: float
    delta_sri_pct: float
    post_upgrade_sri_pct: float
    post_upgrade_sri_class: SriClass
    sri_points_per_1000_eur: float | None
    simple_payback_years: float | None
    applicable: bool
    selected: bool


class RetrofitPortfolioDict(TypedDict):
    budget_eur: float
    selected_package_ids: list[str]
    total_capex_eur: float
    remaining_budget_eur: float
    total_annual_energy_savings_eur: float
    portfolio_simple_payback_years: float | None
    baseline_sri_pct: float
    post_retrofit_sri_pct: float
    delta_sri_pct: float
    baseline_sri_class: SriClass
    post_retrofit_sri_class: SriClass
    portfolio_sri_points_per_1000_eur: float | None
    post_retrofit_sri: SriScoreResult


class RetrofitOptimizationResult(TypedDict):
    optimizer_method: OptimizerMethod
    baseline_sri_pct: float
    baseline_sri_class: SriClass
    ranked_packages: list[RetrofitPackageEvaluationDict]
    optimal_portfolio: RetrofitPortfolioDict | None


class EpbdSriAssessmentSummaryDict(TypedDict):
    sri_pct: float
    sri_class: SriClass
    epbd_overall_compliant: bool | None
    recommended_retrofit_ids: list[str]
    post_retrofit_sri_pct: float | None
    post_retrofit_sri_class: SriClass | None


class EpbdSriAssessmentResult(TypedDict):
    sri: SriScoreResult
    epbd_compliance: EpbdComplianceResult | None
    retrofit_optimization: RetrofitOptimizationResult | None
    summary: EpbdSriAssessmentSummaryDict


# ---------------------------------------------------------------------------
# Built-In EU SRI Service Catalogue (Method A: 27 services, Method B: 54)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _SriServiceSpec:
    service_id: str
    domain: SriDomain
    name: str
    method_a: bool
    # Tuple indexed by level 0..max_level; each inner 7-tuple aligns with
    # SRI_IMPACT_CRITERIA:
    # (energy_efficiency, maintenance_fault_prediction, comfort, convenience,
    #  health_wellbeing, information_to_occupants, energy_flexibility_storage)
    level_scores: tuple[tuple[int, int, int, int, int, int, int], ...]

    @property
    def max_level(self) -> int:
        return len(self.level_scores) - 1


_SERVICE_SPECS: Final[tuple[_SriServiceSpec, ...]] = (
    # --- 1. Heating (10 services; 4 in Method A) ---
    _SriServiceSpec(
        service_id="H-1a",
        domain="heating",
        name="Heat emission control",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 1, 0, 0, 0),
            (2, 0, 2, 1, 1, 0, 0),
            (2, 1, 2, 2, 1, 1, 1),
            (3, 1, 3, 3, 2, 1, 1),
        ),
    ),
    _SriServiceSpec(
        service_id="H-1b",
        domain="heating",
        name="Emission control for TABS (heating mode)",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 1, 0, 0, 0),
            (2, 1, 2, 1, 1, 0, 1),
            (3, 1, 3, 2, 1, 1, 2),
        ),
    ),
    _SriServiceSpec(
        service_id="H-1c",
        domain="heating",
        name="Control of distribution fluid temperature (supply or return)",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 0, 0, 0, 0),
            (2, 1, 1, 1, 0, 0, 0),
            (2, 1, 2, 1, 1, 1, 1),
            (3, 1, 2, 2, 1, 1, 1),
        ),
    ),
    _SriServiceSpec(
        service_id="H-1d",
        domain="heating",
        name="Control of distribution pumps in networks",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 0, 0, 0, 0, 0),
            (2, 1, 0, 1, 0, 0, 0),
            (2, 1, 1, 1, 0, 0, 0),
            (3, 2, 1, 1, 0, 1, 0),
        ),
    ),
    _SriServiceSpec(
        service_id="H-1f",
        domain="heating",
        name="Thermal Energy Storage (TES) for building heating",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 0, 0, 0, 0, 1),
            (2, 0, 1, 1, 0, 0, 2),
            (2, 1, 1, 1, 0, 1, 3),
        ),
    ),
    _SriServiceSpec(
        service_id="H-2a",
        domain="heating",
        name="Heat generator control (all except heat pumps)",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 0, 0, 0, 0),
            (2, 1, 1, 1, 0, 0, 0),
            (3, 1, 2, 1, 1, 0, 1),
        ),
    ),
    _SriServiceSpec(
        service_id="H-2b",
        domain="heating",
        name="Heat generator control (for heat pumps)",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 0, 0, 0, 0),
            (2, 1, 1, 1, 0, 0, 1),
            (3, 1, 2, 1, 1, 1, 2),
        ),
    ),
    _SriServiceSpec(
        service_id="H-2d",
        domain="heating",
        name="Sequencing in case of different heat generators",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 0, 0, 0, 0, 0),
            (2, 1, 0, 1, 0, 0, 1),
            (3, 1, 1, 1, 0, 1, 2),
        ),
    ),
    _SriServiceSpec(
        service_id="H-3",
        domain="heating",
        name="Report information regarding heating system performance",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (0, 1, 0, 0, 0, 1, 0),
            (1, 2, 0, 1, 0, 2, 0),
            (1, 2, 0, 1, 1, 3, 0),
            (2, 3, 0, 2, 1, 3, 1),
        ),
    ),
    _SriServiceSpec(
        service_id="H-4",
        domain="heating",
        name="Flexibility and grid interaction (heating)",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 0, 0, 0, 0, 1),
            (1, 1, 0, 1, 0, 1, 2),
            (2, 1, 1, 1, 0, 2, 3),
            (2, 2, 1, 2, 0, 2, 3),
        ),
    ),
    # --- 2. Domestic Hot Water (5 services; 2 in Method A) ---
    _SriServiceSpec(
        service_id="DHW-1a",
        domain="dhw",
        name="Control of DHW storage charging (direct electric / integrated)",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 1, 0, 0, 1),
            (2, 1, 1, 1, 1, 0, 2),
            (3, 1, 2, 2, 1, 1, 3),
        ),
    ),
    _SriServiceSpec(
        service_id="DHW-1b",
        domain="dhw",
        name="Control of DHW storage charging (hot water generation)",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 1, 0, 0, 0),
            (2, 1, 1, 1, 1, 0, 1),
            (3, 1, 2, 2, 1, 1, 2),
        ),
    ),
    _SriServiceSpec(
        service_id="DHW-1d",
        domain="dhw",
        name="Control of DHW storage charging with solar collector and supplementary",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 0, 0, 0, 0),
            (2, 1, 1, 1, 1, 1, 1),
            (3, 1, 2, 2, 1, 1, 2),
        ),
    ),
    _SriServiceSpec(
        service_id="DHW-2b",
        domain="dhw",
        name="Sequencing of different DHW generators",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 0, 0, 0, 0, 0),
            (2, 1, 1, 1, 0, 0, 1),
            (3, 1, 1, 1, 1, 1, 2),
        ),
    ),
    _SriServiceSpec(
        service_id="DHW-3",
        domain="dhw",
        name="Report information regarding domestic hot water performance",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (0, 1, 0, 0, 0, 1, 0),
            (1, 2, 0, 1, 1, 2, 0),
            (1, 2, 0, 1, 1, 3, 1),
            (2, 3, 1, 2, 1, 3, 1),
        ),
    ),
    # --- 3. Cooling (10 services; 4 in Method A) ---
    _SriServiceSpec(
        service_id="C-1a",
        domain="cooling",
        name="Cooling emission control",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 1, 0, 0, 0),
            (2, 0, 2, 1, 1, 0, 0),
            (2, 1, 2, 2, 1, 1, 1),
            (3, 1, 3, 3, 2, 1, 1),
        ),
    ),
    _SriServiceSpec(
        service_id="C-1b",
        domain="cooling",
        name="Emission control for TABS (cooling mode)",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 1, 0, 0, 0),
            (2, 1, 2, 1, 1, 0, 1),
            (3, 1, 3, 2, 1, 1, 2),
        ),
    ),
    _SriServiceSpec(
        service_id="C-1c",
        domain="cooling",
        name="Control of distribution network chilled water temperature",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 0, 0, 0, 0),
            (2, 1, 1, 1, 0, 0, 0),
            (2, 1, 2, 1, 1, 1, 1),
            (3, 1, 2, 2, 1, 1, 1),
        ),
    ),
    _SriServiceSpec(
        service_id="C-1d",
        domain="cooling",
        name="Control of distribution pumps in cooling networks",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 0, 0, 0, 0, 0),
            (2, 1, 0, 1, 0, 0, 0),
            (2, 1, 1, 1, 0, 0, 0),
            (3, 2, 1, 1, 0, 1, 0),
        ),
    ),
    _SriServiceSpec(
        service_id="C-1f",
        domain="cooling",
        name="Interlock between heating and cooling control",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 0, 0, 0, 0),
            (2, 1, 2, 1, 1, 0, 0),
            (3, 1, 2, 2, 1, 1, 0),
        ),
    ),
    _SriServiceSpec(
        service_id="C-1g",
        domain="cooling",
        name="Control of Thermal Energy Storage (TES) operation (cooling)",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 0, 0, 0, 0, 1),
            (2, 0, 1, 1, 0, 0, 2),
            (2, 1, 1, 1, 0, 1, 3),
        ),
    ),
    _SriServiceSpec(
        service_id="C-2a",
        domain="cooling",
        name="Generator control for cooling",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 0, 0, 0, 0),
            (2, 1, 1, 1, 0, 0, 1),
            (3, 1, 2, 1, 1, 0, 2),
        ),
    ),
    _SriServiceSpec(
        service_id="C-2b",
        domain="cooling",
        name="Sequencing of different cooling generators",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 0, 0, 0, 0, 0),
            (2, 1, 0, 1, 0, 0, 1),
            (3, 1, 1, 1, 0, 1, 2),
        ),
    ),
    _SriServiceSpec(
        service_id="C-3",
        domain="cooling",
        name="Report information regarding cooling system performance",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (0, 1, 0, 0, 0, 1, 0),
            (1, 2, 0, 1, 0, 2, 0),
            (1, 2, 0, 1, 1, 3, 0),
            (2, 3, 0, 2, 1, 3, 1),
        ),
    ),
    _SriServiceSpec(
        service_id="C-4",
        domain="cooling",
        name="Flexibility and grid interaction (cooling)",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 0, 0, 0, 0, 1),
            (1, 1, 0, 1, 0, 1, 2),
            (2, 1, 1, 1, 0, 2, 3),
            (2, 2, 1, 2, 0, 2, 3),
        ),
    ),
    # --- 4. Ventilation (6 services; 3 in Method A) ---
    _SriServiceSpec(
        service_id="V-1a",
        domain="ventilation",
        name="Supply air flow control at the room level",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 1, 1, 0, 0),
            (2, 0, 2, 1, 2, 0, 0),
            (2, 1, 2, 2, 3, 1, 0),
            (3, 1, 3, 2, 3, 1, 0),
        ),
    ),
    _SriServiceSpec(
        service_id="V-1c",
        domain="ventilation",
        name="Air flow or pressure control at the air handler level",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 0, 0, 0, 0, 0),
            (2, 1, 1, 1, 1, 0, 0),
            (2, 1, 1, 1, 1, 1, 0),
            (3, 2, 2, 2, 2, 1, 0),
        ),
    ),
    _SriServiceSpec(
        service_id="V-2c",
        domain="ventilation",
        name="Heat recovery control: prevention of overheating",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 0, 1, 0, 0),
            (2, 1, 2, 1, 1, 0, 0),
            (3, 1, 2, 2, 2, 1, 0),
        ),
    ),
    _SriServiceSpec(
        service_id="V-2d",
        domain="ventilation",
        name="Supply air temperature control at the air handling unit",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 0, 0, 0, 0),
            (2, 1, 2, 1, 1, 0, 0),
            (3, 1, 3, 2, 2, 1, 0),
        ),
    ),
    _SriServiceSpec(
        service_id="V-3",
        domain="ventilation",
        name="Free cooling with mechanical ventilation system",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 1, 1, 0, 0),
            (2, 1, 2, 1, 2, 0, 0),
            (3, 1, 3, 2, 2, 1, 0),
        ),
    ),
    _SriServiceSpec(
        service_id="V-6",
        domain="ventilation",
        name="Reporting information regarding indoor air quality (IAQ)",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (0, 1, 0, 0, 1, 1, 0),
            (1, 1, 1, 1, 2, 2, 0),
            (1, 2, 1, 1, 3, 3, 0),
            (1, 2, 2, 2, 3, 3, 0),
        ),
    ),
    # --- 5. Lighting (2 services; 2 in Method A) ---
    _SriServiceSpec(
        service_id="L-1a",
        domain="lighting",
        name="Occupancy control for indoor lighting",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 0, 1, 0, 0, 0),
            (2, 1, 1, 2, 1, 1, 0),
            (3, 1, 2, 3, 1, 1, 0),
        ),
    ),
    _SriServiceSpec(
        service_id="L-2",
        domain="lighting",
        name="Control artificial lighting power based on daylight levels",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 1, 1, 0, 0),
            (2, 0, 2, 1, 2, 0, 0),
            (2, 1, 2, 2, 2, 1, 0),
            (3, 1, 3, 2, 3, 1, 0),
        ),
    ),
    # --- 6. Dynamic Building Envelope (3 services; 2 in Method A) ---
    _SriServiceSpec(
        service_id="DE-1",
        domain="dynamic_envelope",
        name="Window solar shading control",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 1, 0, 0, 0),
            (2, 0, 2, 2, 1, 0, 0),
            (2, 1, 3, 2, 2, 1, 0),
            (3, 1, 3, 3, 2, 2, 0),
        ),
    ),
    _SriServiceSpec(
        service_id="DE-2",
        domain="dynamic_envelope",
        name="Window open/closed control combined with HVAC",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 1, 1, 0, 0),
            (2, 1, 2, 2, 2, 1, 0),
            (3, 1, 2, 2, 3, 1, 0),
        ),
    ),
    _SriServiceSpec(
        service_id="DE-4",
        domain="dynamic_envelope",
        name="Reporting information regarding dynamic building envelope performance",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (0, 1, 0, 0, 0, 1, 0),
            (1, 2, 0, 1, 0, 2, 0),
            (1, 2, 1, 1, 1, 3, 0),
        ),
    ),
    # --- 7. Electricity (7 services; 3 in Method A) ---
    _SriServiceSpec(
        service_id="E-2",
        domain="electricity",
        name="Reporting information regarding local electricity generation",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (0, 1, 0, 0, 0, 1, 0),
            (1, 2, 0, 1, 0, 2, 0),
            (1, 2, 0, 1, 0, 3, 1),
            (2, 3, 0, 2, 0, 3, 1),
        ),
    ),
    _SriServiceSpec(
        service_id="E-3",
        domain="electricity",
        name="Storage of locally generated electricity (BESS)",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 0, 0, 0, 0, 1),
            (2, 0, 0, 1, 0, 1, 2),
            (2, 1, 0, 1, 0, 1, 3),
            (3, 1, 0, 2, 0, 2, 3),
        ),
    ),
    _SriServiceSpec(
        service_id="E-4",
        domain="electricity",
        name="Optimizing self-consumption of locally generated electricity",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 0, 1, 0, 0, 1),
            (2, 1, 0, 1, 0, 1, 2),
            (3, 1, 0, 2, 0, 2, 3),
        ),
    ),
    _SriServiceSpec(
        service_id="E-5",
        domain="electricity",
        name="Control of combined heat and power plant (CHP)",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 0, 0, 0, 0, 1),
            (2, 1, 0, 1, 0, 0, 2),
            (3, 1, 0, 1, 0, 1, 3),
        ),
    ),
    _SriServiceSpec(
        service_id="E-8",
        domain="electricity",
        name="Support of (micro)grid operation modes",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (0, 0, 0, 1, 0, 0, 1),
            (1, 1, 0, 1, 0, 1, 2),
            (2, 1, 0, 2, 0, 1, 3),
        ),
    ),
    _SriServiceSpec(
        service_id="E-11",
        domain="electricity",
        name="Reporting information regarding energy storage",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (0, 1, 0, 0, 0, 1, 0),
            (1, 2, 0, 1, 0, 2, 0),
            (1, 2, 0, 1, 0, 3, 1),
            (1, 3, 0, 2, 0, 3, 1),
        ),
    ),
    _SriServiceSpec(
        service_id="E-12",
        domain="electricity",
        name="Reporting information regarding electricity consumption",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (0, 1, 0, 0, 0, 1, 0),
            (1, 1, 0, 1, 0, 2, 0),
            (2, 2, 0, 1, 0, 3, 1),
            (2, 2, 0, 2, 0, 3, 1),
        ),
    ),
    # --- 8. Electric Vehicle Charging (3 services; 3 in Method A) ---
    _SriServiceSpec(
        service_id="EV-15",
        domain="ev_charging",
        name="EV charging capacity",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (0, 0, 0, 1, 0, 0, 0),
            (0, 0, 0, 2, 0, 0, 1),
            (1, 0, 0, 2, 0, 1, 1),
            (1, 1, 0, 3, 0, 1, 2),
        ),
    ),
    _SriServiceSpec(
        service_id="EV-16",
        domain="ev_charging",
        name="EV charging grid balancing (smart and bidirectional charging)",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 1, 0, 1, 0, 1, 2),
            (2, 1, 0, 2, 0, 1, 3),
        ),
    ),
    _SriServiceSpec(
        service_id="EV-17",
        domain="ev_charging",
        name="EV charging information and connectivity",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (0, 1, 0, 1, 0, 2, 0),
            (0, 2, 0, 2, 0, 3, 1),
        ),
    ),
    # --- 9. Monitoring and Control (8 services; 4 in Method A) ---
    _SriServiceSpec(
        service_id="MC-3",
        domain="monitoring_control",
        name="Run time management of HVAC systems",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 1, 0, 0, 0),
            (2, 1, 2, 1, 1, 0, 0),
            (3, 1, 2, 2, 1, 1, 1),
        ),
    ),
    _SriServiceSpec(
        service_id="MC-4",
        domain="monitoring_control",
        name="Detecting faults of technical building systems and support to diagnosis",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 2, 1, 1, 1, 1, 0),
            (2, 3, 2, 2, 2, 2, 1),
        ),
    ),
    _SriServiceSpec(
        service_id="MC-9",
        domain="monitoring_control",
        name="Occupancy detection: connected services",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 1, 1, 1, 0, 0),
            (2, 1, 2, 2, 1, 1, 1),
        ),
    ),
    _SriServiceSpec(
        service_id="MC-13",
        domain="monitoring_control",
        name="Central reporting of TBS performance and energy use",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 1, 0, 1, 0, 1, 0),
            (2, 2, 0, 1, 1, 2, 1),
            (2, 3, 1, 2, 1, 3, 1),
        ),
    ),
    _SriServiceSpec(
        service_id="MC-25",
        domain="monitoring_control",
        name="Smart grid integration",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 0, 0, 1, 0, 0, 1),
            (2, 1, 0, 1, 0, 1, 2),
            (2, 1, 0, 2, 0, 2, 3),
        ),
    ),
    _SriServiceSpec(
        service_id="MC-28",
        domain="monitoring_control",
        name="Reporting information regarding DSM performance and operation",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (0, 1, 0, 0, 0, 1, 1),
            (1, 1, 0, 1, 0, 2, 1),
            (1, 2, 0, 2, 0, 3, 2),
        ),
    ),
    _SriServiceSpec(
        service_id="MC-29",
        domain="monitoring_control",
        name="Override of DSM control",
        method_a=False,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (0, 0, 1, 1, 0, 1, 1),
            (0, 0, 2, 2, 1, 1, 2),
        ),
    ),
    _SriServiceSpec(
        service_id="MC-30",
        domain="monitoring_control",
        name="Single platform for automated control and coordination between TBS",
        method_a=True,
        level_scores=(
            (0, 0, 0, 0, 0, 0, 0),
            (1, 1, 1, 2, 1, 1, 1),
            (2, 2, 2, 3, 2, 2, 2),
        ),
    ),
)

_CATALOGUE_B: Final[Mapping[str, _SriServiceSpec]] = MappingProxyType(
    {spec.service_id: spec for spec in _SERVICE_SPECS}
)
_CATALOGUE_A: Final[Mapping[str, _SriServiceSpec]] = MappingProxyType(
    {spec.service_id: spec for spec in _SERVICE_SPECS if spec.method_a}
)


# ---------------------------------------------------------------------------
# Climate-Zone & Building-Type Domain Weight Presets (Annex VI)
# ---------------------------------------------------------------------------


def _domain_weights_map(
    weights: tuple[float, float, float, float, float, float, float, float, float],
) -> Mapping[SriDomain, float]:
    return MappingProxyType(
        {domain: weight for domain, weight in zip(SRI_DOMAINS, weights, strict=True)}
    )


_NON_ENERGY_WEIGHTS: Final[
    Mapping[BuildingType, Mapping[SriImpactCriterion, Mapping[SriDomain, float]]]
] = MappingProxyType(
    {
        "residential": MappingProxyType(
            {
                "maintenance_fault_prediction": _domain_weights_map(
                    (0.24, 0.14, 0.08, 0.14, 0.04, 0.06, 0.12, 0.06, 0.12)
                ),
                "comfort": _domain_weights_map(
                    (0.28, 0.10, 0.14, 0.18, 0.12, 0.12, 0.00, 0.00, 0.06)
                ),
                "convenience": _domain_weights_map(
                    (0.16, 0.10, 0.10, 0.10, 0.12, 0.10, 0.08, 0.12, 0.12)
                ),
                "health_wellbeing": _domain_weights_map(
                    (0.22, 0.08, 0.12, 0.30, 0.12, 0.10, 0.00, 0.00, 0.06)
                ),
                "information_to_occupants": _domain_weights_map(
                    (0.16, 0.10, 0.08, 0.12, 0.04, 0.06, 0.18, 0.10, 0.16)
                ),
            }
        ),
        "non_residential": MappingProxyType(
            {
                "maintenance_fault_prediction": _domain_weights_map(
                    (0.18, 0.06, 0.16, 0.16, 0.10, 0.06, 0.10, 0.06, 0.12)
                ),
                "comfort": _domain_weights_map(
                    (0.20, 0.04, 0.20, 0.20, 0.16, 0.14, 0.00, 0.00, 0.06)
                ),
                "convenience": _domain_weights_map(
                    (0.14, 0.04, 0.14, 0.12, 0.14, 0.10, 0.08, 0.12, 0.12)
                ),
                "health_wellbeing": _domain_weights_map(
                    (0.18, 0.04, 0.16, 0.32, 0.14, 0.10, 0.00, 0.00, 0.06)
                ),
                "information_to_occupants": _domain_weights_map(
                    (0.14, 0.06, 0.12, 0.14, 0.06, 0.06, 0.16, 0.10, 0.16)
                ),
            }
        ),
    }
)

_ENERGY_WEIGHTS_BY_ZONE: Final[
    Mapping[
        tuple[ClimateZone, BuildingType],
        Mapping[SriImpactCriterion, Mapping[SriDomain, float]],
    ]
] = MappingProxyType(
    {
        ("western_europe", "residential"): MappingProxyType(
            {
                "energy_efficiency": _domain_weights_map(
                    (0.36, 0.14, 0.04, 0.10, 0.06, 0.06, 0.12, 0.02, 0.10)
                ),
                "energy_flexibility_storage": _domain_weights_map(
                    (0.26, 0.12, 0.04, 0.00, 0.00, 0.00, 0.26, 0.18, 0.14)
                ),
            }
        ),
        ("western_europe", "non_residential"): MappingProxyType(
            {
                "energy_efficiency": _domain_weights_map(
                    (0.24, 0.05, 0.14, 0.16, 0.14, 0.07, 0.08, 0.02, 0.10)
                ),
                "energy_flexibility_storage": _domain_weights_map(
                    (0.20, 0.05, 0.15, 0.00, 0.00, 0.00, 0.24, 0.20, 0.16)
                ),
            }
        ),
        ("northern_europe", "residential"): MappingProxyType(
            {
                "energy_efficiency": _domain_weights_map(
                    (0.42, 0.15, 0.02, 0.12, 0.06, 0.04, 0.08, 0.02, 0.09)
                ),
                "energy_flexibility_storage": _domain_weights_map(
                    (0.34, 0.14, 0.02, 0.00, 0.00, 0.00, 0.18, 0.18, 0.14)
                ),
            }
        ),
        ("northern_europe", "non_residential"): MappingProxyType(
            {
                "energy_efficiency": _domain_weights_map(
                    (0.32, 0.06, 0.08, 0.18, 0.14, 0.05, 0.06, 0.02, 0.09)
                ),
                "energy_flexibility_storage": _domain_weights_map(
                    (0.28, 0.06, 0.08, 0.00, 0.00, 0.00, 0.20, 0.22, 0.16)
                ),
            }
        ),
        ("central_europe", "residential"): MappingProxyType(
            {
                "energy_efficiency": _domain_weights_map(
                    (0.38, 0.14, 0.05, 0.10, 0.05, 0.06, 0.11, 0.02, 0.09)
                ),
                "energy_flexibility_storage": _domain_weights_map(
                    (0.28, 0.12, 0.05, 0.00, 0.00, 0.00, 0.25, 0.16, 0.14)
                ),
            }
        ),
        ("central_europe", "non_residential"): MappingProxyType(
            {
                "energy_efficiency": _domain_weights_map(
                    (0.26, 0.05, 0.14, 0.16, 0.13, 0.07, 0.08, 0.02, 0.09)
                ),
                "energy_flexibility_storage": _domain_weights_map(
                    (0.22, 0.05, 0.15, 0.00, 0.00, 0.00, 0.24, 0.18, 0.16)
                ),
            }
        ),
        ("southern_europe", "residential"): MappingProxyType(
            {
                "energy_efficiency": _domain_weights_map(
                    (0.18, 0.14, 0.22, 0.07, 0.06, 0.10, 0.13, 0.02, 0.08)
                ),
                "energy_flexibility_storage": _domain_weights_map(
                    (0.12, 0.10, 0.22, 0.00, 0.00, 0.00, 0.28, 0.14, 0.14)
                ),
            }
        ),
        ("southern_europe", "non_residential"): MappingProxyType(
            {
                "energy_efficiency": _domain_weights_map(
                    (0.12, 0.04, 0.26, 0.14, 0.13, 0.11, 0.10, 0.02, 0.08)
                ),
                "energy_flexibility_storage": _domain_weights_map(
                    (0.10, 0.04, 0.26, 0.00, 0.00, 0.00, 0.26, 0.18, 0.16)
                ),
            }
        ),
        ("eastern_europe", "residential"): MappingProxyType(
            {
                "energy_efficiency": _domain_weights_map(
                    (0.40, 0.14, 0.05, 0.09, 0.05, 0.05, 0.11, 0.02, 0.09)
                ),
                "energy_flexibility_storage": _domain_weights_map(
                    (0.30, 0.12, 0.06, 0.00, 0.00, 0.00, 0.24, 0.14, 0.14)
                ),
            }
        ),
        ("eastern_europe", "non_residential"): MappingProxyType(
            {
                "energy_efficiency": _domain_weights_map(
                    (0.28, 0.05, 0.13, 0.15, 0.13, 0.06, 0.09, 0.02, 0.09)
                ),
                "energy_flexibility_storage": _domain_weights_map(
                    (0.24, 0.05, 0.14, 0.00, 0.00, 0.00, 0.24, 0.17, 0.16)
                ),
            }
        ),
    }
)


# ---------------------------------------------------------------------------
# Strict Input Validation Helpers
# ---------------------------------------------------------------------------


def _require_mapping(value: object, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"'{name}' must be a mapping, got {type(value).__name__}.")
    return value


def _require_bool(value: object, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"'{name}' must be a bool, got {type(value).__name__}.")
    return value


def _require_int(
    value: object,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{name}' must be an int (not bool), got {value!r}.")
    if min_value is not None and value < min_value:
        raise ValueError(f"'{name}' must be >= {min_value}, got {value}.")
    if max_value is not None and value > max_value:
        raise ValueError(f"'{name}' must be <= {max_value}, got {value}.")
    return value


def _require_finite_float(
    value: object,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"'{name}' must be a finite number (not bool), got {value!r}.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"'{name}' must be finite (not NaN or Inf), got {value!r}.")
    if min_value is not None:
        if strict_min and result <= min_value:
            raise ValueError(f"'{name}' must be > {min_value}, got {result}.")
        if not strict_min and result < min_value:
            raise ValueError(f"'{name}' must be >= {min_value}, got {result}.")
    if max_value is not None and result > max_value:
        raise ValueError(f"'{name}' must be <= {max_value}, got {result}.")
    return result


def _require_non_empty_str(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"'{name}' must be a non-empty string, got {value!r}.")
    return value


def _resolve_method(raw_method: object) -> SriMethod:
    if raw_method == "A":
        return "A"
    if raw_method == "B":
        return "B"
    raise ValueError(f"'method' must be 'A' or 'B', got {raw_method!r}.")


def _resolve_building_type(raw_bt: object) -> BuildingType:
    if raw_bt == "residential":
        return "residential"
    if raw_bt == "non_residential":
        return "non_residential"
    raise ValueError(
        f"'building_type' must be 'residential' or 'non_residential', got {raw_bt!r}."
    )


def _resolve_building_category(raw_cat: object) -> BuildingCategory:
    if not isinstance(raw_cat, str) or raw_cat not in BUILDING_CATEGORIES:
        raise ValueError(
            f"'building_category' must be one of {BUILDING_CATEGORIES}, got {raw_cat!r}."
        )
    for cat in BUILDING_CATEGORIES:
        if cat == raw_cat:
            return cat
    raise ValueError(f"Unsupported building category: {raw_cat!r}.")  # pragma: no cover


def _resolve_country_and_zone(
    raw_country: object,
    raw_climate_zone: object,
) -> tuple[str, ClimateZone]:
    country_str = _require_non_empty_str(raw_country, "country").strip().upper()
    if country_str not in COUNTRY_CLIMATE_ZONE:
        raise ValueError(
            f"Unsupported 'country' {country_str!r}. "
            f"Supported: {sorted(COUNTRY_CLIMATE_ZONE)}."
        )
    if raw_climate_zone is None:
        return country_str, COUNTRY_CLIMATE_ZONE[country_str]
    if not isinstance(raw_climate_zone, str) or raw_climate_zone not in CLIMATE_ZONES:
        raise ValueError(
            f"'climate_zone' must be one of {CLIMATE_ZONES}, got {raw_climate_zone!r}."
        )
    for zone in CLIMATE_ZONES:
        if zone == raw_climate_zone:
            return country_str, zone
    raise ValueError(
        f"Unsupported climate zone: {raw_climate_zone!r}."
    )  # pragma: no cover


def _resolve_catalogue(method: SriMethod) -> Mapping[str, _SriServiceSpec]:
    return _CATALOGUE_A if method == "A" else _CATALOGUE_B


def _build_weight_matrix(
    climate_zone: ClimateZone,
    building_type: BuildingType,
    custom_domain_weights: object = None,
) -> dict[SriImpactCriterion, dict[SriDomain, float]]:
    energy_part = _ENERGY_WEIGHTS_BY_ZONE[(climate_zone, building_type)]
    non_energy_part = _NON_ENERGY_WEIGHTS[building_type]
    matrix: dict[SriImpactCriterion, dict[SriDomain, float]] = {}
    for criterion in SRI_IMPACT_CRITERIA:
        source = (
            energy_part[criterion]
            if criterion in energy_part
            else non_energy_part[criterion]
        )
        matrix[criterion] = {domain: source[domain] for domain in SRI_DOMAINS}

    if custom_domain_weights is None:
        return matrix

    custom_map = _require_mapping(custom_domain_weights, "custom_domain_weights")
    for raw_crit, raw_dom_weights in custom_map.items():
        if not isinstance(raw_crit, str) or raw_crit not in SRI_IMPACT_CRITERIA:
            raise ValueError(
                f"Unknown impact criterion in 'custom_domain_weights': {raw_crit!r}."
            )
        crit_key: SriImpactCriterion = next(
            c for c in SRI_IMPACT_CRITERIA if c == raw_crit
        )
        dom_map = _require_mapping(
            raw_dom_weights, f"custom_domain_weights[{crit_key!r}]"
        )
        updated: dict[SriDomain, float] = {domain: 0.0 for domain in SRI_DOMAINS}
        for raw_dom, raw_w in dom_map.items():
            if not isinstance(raw_dom, str) or raw_dom not in SRI_DOMAINS:
                raise ValueError(
                    f"Unknown domain {raw_dom!r} in custom weights for {crit_key!r}."
                )
            dom_key: SriDomain = next(d for d in SRI_DOMAINS if d == raw_dom)
            updated[dom_key] = _require_finite_float(
                raw_w,
                f"custom_domain_weights[{crit_key!r}][{dom_key!r}]",
                min_value=0.0,
            )
        total_w = math.fsum(updated.values())
        if total_w <= 0.0:
            raise ValueError(
                f"Custom weights for criterion {crit_key!r} must have positive sum."
            )
        matrix[crit_key] = {domain: updated[domain] / total_w for domain in SRI_DOMAINS}
    return matrix


def _resolve_service_states(
    catalogue: Mapping[str, _SriServiceSpec],
    raw_service_states: object,
    raw_excluded_domains: object,
) -> tuple[dict[str, tuple[bool, int]], set[SriDomain]]:
    excluded_domains: set[SriDomain] = set()
    if raw_excluded_domains is not None:
        if isinstance(raw_excluded_domains, (str, bytes)) or not isinstance(
            raw_excluded_domains, Sequence
        ):
            raise ValueError("'excluded_domains' must be a sequence of domain names.")
        for item in raw_excluded_domains:
            if not isinstance(item, str) or item not in SRI_DOMAINS:
                raise ValueError(
                    f"Unknown domain in 'excluded_domains': {item!r}. "
                    f"Valid domains: {SRI_DOMAINS}."
                )
            dom_key: SriDomain = next(d for d in SRI_DOMAINS if d == item)
            excluded_domains.add(dom_key)

    resolved: dict[str, tuple[bool, int]] = {
        sid: (spec.domain not in excluded_domains, 0) for sid, spec in catalogue.items()
    }

    if raw_service_states is None:
        return resolved, excluded_domains

    states_map = _require_mapping(raw_service_states, "service_states")
    for raw_sid, raw_state in states_map.items():
        if not isinstance(raw_sid, str) or raw_sid not in catalogue:
            if isinstance(raw_sid, str) and raw_sid in _CATALOGUE_B:
                raise ValueError(
                    f"Service {raw_sid!r} belongs to Method B catalogue; "
                    f"set method='B' to evaluate it."
                )
            raise ValueError(f"Unknown SRI service_id: {raw_sid!r}.")
        spec = catalogue[raw_sid]
        if isinstance(raw_state, Mapping):
            allowed_keys = {"level", "applicable"}
            unknown_keys = set(raw_state.keys()) - allowed_keys
            if unknown_keys:
                raise ValueError(
                    f"Unknown keys {sorted(unknown_keys)} in service_states[{raw_sid!r}]."
                )
            applicable_raw = raw_state.get("applicable", True)
            applicable = _require_bool(
                applicable_raw, f"service_states[{raw_sid!r}]['applicable']"
            )
            if applicable and spec.domain in excluded_domains:
                raise ValueError(
                    f"Service {raw_sid!r} is marked applicable=True, but its domain "
                    f"{spec.domain!r} is in 'excluded_domains'."
                )
            if "level" in raw_state:
                level = _require_int(
                    raw_state["level"],
                    f"service_states[{raw_sid!r}]['level']",
                    min_value=0,
                    max_value=spec.max_level,
                )
            elif not applicable:
                level = 0
            else:
                raise ValueError(
                    f"service_states[{raw_sid!r}] must specify 'level' when applicable=True."
                )
            resolved[raw_sid] = (applicable, level)
        else:
            if spec.domain in excluded_domains:
                raise ValueError(
                    f"Service {raw_sid!r} specifies a level, but its domain "
                    f"{spec.domain!r} is in 'excluded_domains'."
                )
            level = _require_int(
                raw_state,
                f"service_states[{raw_sid!r}]",
                min_value=0,
                max_value=spec.max_level,
            )
            resolved[raw_sid] = (True, level)

    return resolved, excluded_domains


# ---------------------------------------------------------------------------
# Public Helper Functions
# ---------------------------------------------------------------------------


def classify_sri_score(sri_pct: float) -> SriClass:
    """Map an SRI percentage score in [0.0, 100.0] to official EU class A-G."""
    score = _require_finite_float(sri_pct, "sri_pct", min_value=0.0, max_value=100.0)
    for threshold, label in SRI_CLASS_THRESHOLDS:
        if score >= threshold:
            return label
    return "G"  # pragma: no cover


def get_sri_service_catalogue(method: SriMethod = "A") -> dict[str, Any]:
    """Return a fresh dict describing the EU SRI service catalogue for Method A or B."""
    resolved_method = _resolve_method(method)
    catalogue = _resolve_catalogue(resolved_method)
    services_out: dict[str, dict[str, Any]] = {}
    for sid, spec in catalogue.items():
        services_out[sid] = {
            "service_id": spec.service_id,
            "domain": spec.domain,
            "name": spec.name,
            "method_a": spec.method_a,
            "max_level": spec.max_level,
            "level_scores": [
                {
                    criterion: row[idx]
                    for idx, criterion in enumerate(SRI_IMPACT_CRITERIA)
                }
                for row in spec.level_scores
            ],
        }
    return {
        "method": resolved_method,
        "service_count": len(services_out),
        "domains": list(SRI_DOMAINS),
        "impact_criteria": list(SRI_IMPACT_CRITERIA),
        "services": services_out,
    }


def get_sri_weight_profile(
    country: str = "NL",
    building_type: BuildingType = "non_residential",
    climate_zone: ClimateZone | None = None,
) -> dict[str, Any]:
    """Return a fresh dict of EU SRI domain weights for a country/climate & building type."""
    resolved_country, resolved_zone = _resolve_country_and_zone(country, climate_zone)
    resolved_bt = _resolve_building_type(building_type)
    weights = _build_weight_matrix(resolved_zone, resolved_bt)
    return {
        "country": resolved_country,
        "climate_zone": resolved_zone,
        "building_type": resolved_bt,
        "pillar_criteria_weights": {
            pillar: dict(crit_map)
            for pillar, crit_map in SRI_PILLAR_CRITERIA_WEIGHTS.items()
        },
        "domain_weights": {
            criterion: dict(dom_map) for criterion, dom_map in weights.items()
        },
    }


# ---------------------------------------------------------------------------
# 1. Official EU 2020/2155 SRI 9-Domain x 7-Impact Weighted Triage Engine
# ---------------------------------------------------------------------------


def _evaluate_sri_resolved(
    *,
    method: SriMethod,
    country: str,
    climate_zone: ClimateZone,
    building_type: BuildingType,
    catalogue: Mapping[str, _SriServiceSpec],
    resolved_states: Mapping[str, tuple[bool, int]],
    weight_matrix: Mapping[SriImpactCriterion, Mapping[SriDomain, float]],
) -> SriScoreResult:
    # Step 1: Aggregate actual and maximum ordinal impact scores per (domain, criterion)
    domain_actual: dict[SriDomain, dict[SriImpactCriterion, float]] = {
        d: {c: 0.0 for c in SRI_IMPACT_CRITERIA} for d in SRI_DOMAINS
    }
    domain_max: dict[SriDomain, dict[SriImpactCriterion, float]] = {
        d: {c: 0.0 for c in SRI_IMPACT_CRITERIA} for d in SRI_DOMAINS
    }
    domain_applicable_counts: dict[SriDomain, int] = {d: 0 for d in SRI_DOMAINS}
    services_out: dict[str, SriServiceResultDict] = {}
    applicable_service_count = 0

    by_domain_actual_terms: dict[tuple[SriDomain, SriImpactCriterion], list[float]] = {
        (d, c): [] for d in SRI_DOMAINS for c in SRI_IMPACT_CRITERIA
    }
    by_domain_max_terms: dict[tuple[SriDomain, SriImpactCriterion], list[float]] = {
        (d, c): [] for d in SRI_DOMAINS for c in SRI_IMPACT_CRITERIA
    }

    for sid, spec in catalogue.items():
        applicable, level = resolved_states[sid]
        lvl_row = spec.level_scores[level]
        max_row = spec.level_scores[spec.max_level]
        impact_map: dict[SriImpactCriterion, int] = {
            c: lvl_row[i] for i, c in enumerate(SRI_IMPACT_CRITERIA)
        }
        max_map: dict[SriImpactCriterion, int] = {
            c: max_row[i] for i, c in enumerate(SRI_IMPACT_CRITERIA)
        }
        services_out[sid] = {
            "service_id": sid,
            "domain": spec.domain,
            "name": spec.name,
            "applicable": applicable,
            "level": level,
            "max_level": spec.max_level,
            "impact_scores": impact_map,
            "max_impact_scores": max_map,
        }
        if applicable:
            applicable_service_count += 1
            domain_applicable_counts[spec.domain] += 1
            for i, c in enumerate(SRI_IMPACT_CRITERIA):
                by_domain_actual_terms[(spec.domain, c)].append(float(lvl_row[i]))
                by_domain_max_terms[(spec.domain, c)].append(float(max_row[i]))

    if applicable_service_count == 0:
        raise ValueError(
            "At least one SRI service must be applicable to compute an SRI score."
        )

    for d in SRI_DOMAINS:
        for c in SRI_IMPACT_CRITERIA:
            domain_actual[d][c] = math.fsum(by_domain_actual_terms[(d, c)])
            domain_max[d][c] = math.fsum(by_domain_max_terms[(d, c)])

    # Step 2: Domain x criterion ratio scores (None when max_score == 0)
    domain_impact_ratio: dict[SriDomain, dict[SriImpactCriterion, float | None]] = {
        d: {} for d in SRI_DOMAINS
    }
    domain_impact_scores_pct: dict[
        SriDomain, dict[SriImpactCriterion, float | None]
    ] = {d: {} for d in SRI_DOMAINS}
    for d in SRI_DOMAINS:
        for c in SRI_IMPACT_CRITERIA:
            denom = domain_max[d][c]
            if denom > 0.0:
                ratio = domain_actual[d][c] / denom
                domain_impact_ratio[d][c] = ratio
                domain_impact_scores_pct[d][c] = min(100.0, max(0.0, ratio * 100.0))
            else:
                domain_impact_ratio[d][c] = None
                domain_impact_scores_pct[d][c] = None

    # Step 3: Exact EU triage weight renormalization per impact criterion
    normalized_weights: dict[SriImpactCriterion, dict[SriDomain, float]] = {}
    impact_scores_pct: dict[SriImpactCriterion, float | None] = {}
    for c in SRI_IMPACT_CRITERIA:
        active_entries: list[tuple[SriDomain, float, float]] = []
        for d in SRI_DOMAINS:
            w_raw = weight_matrix[c][d]
            ratio_opt = domain_impact_ratio[d][c]
            if ratio_opt is not None and w_raw > 0.0:
                active_entries.append((d, w_raw, ratio_opt))

        total_w = math.fsum(w_raw for _, w_raw, _ in active_entries)
        if total_w > 0.0:
            norm_map: dict[SriDomain, float] = {d: 0.0 for d in SRI_DOMAINS}
            weighted_terms: list[float] = []
            for d, w_raw, ratio_val in active_entries:
                norm_map[d] = w_raw / total_w
                weighted_terms.append(w_raw * ratio_val)
            normalized_weights[c] = norm_map
            raw_impact_pct = (math.fsum(weighted_terms) / total_w) * 100.0
            impact_scores_pct[c] = min(100.0, max(0.0, raw_impact_pct))
        else:
            normalized_weights[c] = {d: 0.0 for d in SRI_DOMAINS}
            impact_scores_pct[c] = None

    # Step 4: 3 Key Functionality Pillars (weighted 1/3 each per Annex V)
    pillar_scores_pct: dict[SriPillar, float | None] = {}
    active_pillar_values: list[float] = []
    effective_criterion_weight: dict[SriImpactCriterion, float] = {
        c: 0.0 for c in SRI_IMPACT_CRITERIA
    }
    active_pillars: list[SriPillar] = []
    pillar_active_criteria: dict[SriPillar, list[tuple[SriImpactCriterion, float]]] = {}

    for pillar in SRI_PILLARS:
        crit_weights = SRI_PILLAR_CRITERIA_WEIGHTS[pillar]
        active_pairs: list[tuple[SriImpactCriterion, float]] = []
        for c, wc in crit_weights.items():
            if impact_scores_pct[c] is not None and wc > 0.0:
                active_pairs.append((c, wc))
        pillar_active_criteria[pillar] = active_pairs
        w_pillar_sum = math.fsum(wc for _, wc in active_pairs)
        if w_pillar_sum > 0.0:
            p_terms: list[float] = []
            for c, wc in active_pairs:
                c_score = impact_scores_pct[c]
                if c_score is not None:
                    p_terms.append(wc * c_score)
            p_num = math.fsum(p_terms)
            p_score = min(100.0, max(0.0, p_num / w_pillar_sum))
            pillar_scores_pct[pillar] = p_score
            active_pillar_values.append(p_score)
            active_pillars.append(pillar)
        else:
            pillar_scores_pct[pillar] = None

    if not active_pillar_values:
        raise ValueError(
            "No applicable SRI services contribute to any positively weighted "
            "impact criterion."
        )

    n_active_pillars = len(active_pillar_values)
    for pillar in active_pillars:
        active_pairs = pillar_active_criteria[pillar]
        w_pillar_sum = math.fsum(wc for _, wc in active_pairs)
        for c, wc in active_pairs:
            effective_criterion_weight[c] = (wc / w_pillar_sum) / n_active_pillars

    sri_pct = min(
        100.0,
        max(0.0, math.fsum(active_pillar_values) / float(n_active_pillars)),
    )
    sri_class = classify_sri_score(sri_pct)

    # Step 5: Aggregate domain scores (weighted by each criterion's effective weight)
    domain_scores_pct: dict[SriDomain, float | None] = {}
    for d in SRI_DOMAINS:
        if domain_applicable_counts[d] == 0:
            domain_scores_pct[d] = None
            continue
        dom_num_terms: list[float] = []
        dom_den_terms: list[float] = []
        for c in SRI_IMPACT_CRITERIA:
            ratio_opt = domain_impact_ratio[d][c]
            w_eff = effective_criterion_weight[c] * normalized_weights[c][d]
            if ratio_opt is not None and w_eff > 0.0:
                dom_num_terms.append(w_eff * ratio_opt)
                dom_den_terms.append(w_eff)
        dom_den = math.fsum(dom_den_terms)
        if dom_den > 0.0:
            domain_scores_pct[d] = min(
                100.0, max(0.0, (math.fsum(dom_num_terms) / dom_den) * 100.0)
            )
        else:
            # Domain has applicable services, all carrying zero weight in active criteria
            fallback_ratios = [
                r
                for r in (domain_impact_ratio[d][c] for c in SRI_IMPACT_CRITERIA)
                if r is not None
            ]
            if fallback_ratios:
                domain_scores_pct[d] = min(
                    100.0,
                    max(
                        0.0,
                        (math.fsum(fallback_ratios) / float(len(fallback_ratios)))
                        * 100.0,
                    ),
                )
            else:
                domain_scores_pct[d] = None

    applicable_domains = [d for d in SRI_DOMAINS if domain_applicable_counts[d] > 0]
    excluded_domains_out = [d for d in SRI_DOMAINS if domain_applicable_counts[d] == 0]

    return {
        "method": method,
        "country": country,
        "climate_zone": climate_zone,
        "building_type": building_type,
        "sri_pct": sri_pct,
        "sri_class": sri_class,
        "pillar_scores_pct": pillar_scores_pct,
        "impact_scores_pct": impact_scores_pct,
        "domain_scores_pct": domain_scores_pct,
        "domain_impact_scores_pct": domain_impact_scores_pct,
        "normalized_weights": normalized_weights,
        "applicable_domains": applicable_domains,
        "excluded_domains": excluded_domains_out,
        "applicable_service_count": applicable_service_count,
        "total_catalogue_service_count": len(catalogue),
        "services": services_out,
    }


def calculate_sri_score(params: Mapping[str, Any]) -> SriScoreResult:
    """Compute the EU Delegated Regulation (EU) 2020/2155 Smart Readiness Indicator.

    Args:
        params: Input dictionary supporting keys:
            - ``method``: ``"A"`` (simplified 27 services, default) or ``"B"`` (54).
            - ``country``: ISO country code (default ``"NL"``; NL/BE/SE/DE/FR/ES/IT/PL...).
            - ``climate_zone``: Optional climate zone override.
            - ``building_type``: ``"non_residential"`` (default) or ``"residential"``.
            - ``service_states``: Optional mapping of ``service_id`` to either an
              integer functionality level ``0..max_level`` or
              ``{"level": int, "applicable": bool}``. Unlisted services default
              to ``applicable=True, level=0`` (unless in ``excluded_domains``).
            - ``excluded_domains``: Optional sequence of non-applicable domains.
            - ``custom_domain_weights``: Optional mapping
              ``criterion -> {domain: non_negative_weight}`` overriding preset weights.

    Returns:
        Dictionary containing ``sri_pct`` in [0.0, 100.0], ``sri_class`` (A-G),
        pillar scores, 7 impact scores, 9 domain scores, normalized weights,
        and per-service breakdown.
    """
    cfg = _require_mapping(params, "params")
    method = _resolve_method(cfg.get("method", "A"))
    country, climate_zone = _resolve_country_and_zone(
        cfg.get("country", "NL"),
        cfg.get("climate_zone"),
    )
    building_type = _resolve_building_type(cfg.get("building_type", "non_residential"))
    catalogue = _resolve_catalogue(method)
    weight_matrix = _build_weight_matrix(
        climate_zone,
        building_type,
        cfg.get("custom_domain_weights"),
    )
    resolved_states, _ = _resolve_service_states(
        catalogue,
        cfg.get("service_states"),
        cfg.get("excluded_domains"),
    )
    return _evaluate_sri_resolved(
        method=method,
        country=country,
        climate_zone=climate_zone,
        building_type=building_type,
        catalogue=catalogue,
        resolved_states=resolved_states,
        weight_matrix=weight_matrix,
    )


# ---------------------------------------------------------------------------
# 2. EPBD (EU) 2024/1275 BACS, Solar-Ready, EV & ZEB Compliance Gate
# ---------------------------------------------------------------------------


def _evaluate_bacs_gate(
    *,
    is_non_residential: bool,
    assessment_year: int,
    hvac_rated_output_kw: float,
    has_bacs: bool,
    has_automatic_hydronic_balancing: bool,
    gaps: list[EpbdGapDict],
) -> BacsComplianceDict:
    sri_mandatory = is_non_residential and (
        hvac_rated_output_kw > _BACS_IMMEDIATE_KW_THRESHOLD
    )
    if not is_non_residential or hvac_rated_output_kw <= _BACS_MEDIUM_KW_THRESHOLD:
        return {
            "article": "Art. 13",
            "status": "exempt",
            "obligation_active": False,
            "deadline_year": None,
            "compliant_now": True,
            "compliant_at_deadline": True,
            "hvac_rated_output_kw": hvac_rated_output_kw,
            "applicable_threshold_kw": None,
            "has_bacs": has_bacs,
            "has_automatic_hydronic_balancing": has_automatic_hydronic_balancing,
            "sri_assessment_mandatory": sri_mandatory,
        }

    if hvac_rated_output_kw > _BACS_IMMEDIATE_KW_THRESHOLD:
        threshold_kw = _BACS_IMMEDIATE_KW_THRESHOLD
        deadline_year = _BACS_IMMEDIATE_DEADLINE_YEAR
    else:
        threshold_kw = _BACS_MEDIUM_KW_THRESHOLD
        deadline_year = _BACS_MEDIUM_DEADLINE_YEAR

    obligation_active = assessment_year >= deadline_year
    meets_requirements = has_bacs and has_automatic_hydronic_balancing

    if meets_requirements:
        status: ComplianceStatus = "compliant"
        compliant_now = True
        compliant_at_deadline = True
    elif obligation_active:
        status = "non_compliant"
        compliant_now = False
        compliant_at_deadline = False
    else:
        status = "upcoming"
        compliant_now = True
        compliant_at_deadline = False

    if not meets_requirements:
        missing_parts: list[str] = []
        if not has_bacs:
            missing_parts.append(
                "BACS (continuous monitoring, fault detection, benchmarking)"
            )
        if not has_automatic_hydronic_balancing:
            missing_parts.append("automatic hydronic/electronic room balancing")
        gaps.append(
            {
                "article": "Art. 13",
                "gate": "bacs",
                "severity": "mandatory_now" if obligation_active else "upcoming",
                "deadline_year": deadline_year,
                "message": (
                    f"Non-residential HVAC output ({hvac_rated_output_kw:.1f} kW > "
                    f"{threshold_kw:.0f} kW) requires {' and '.join(missing_parts)} "
                    f"by {deadline_year}."
                ),
                "remediation": (
                    f"Install/upgrade {' and '.join(missing_parts)} to satisfy "
                    f"EPBD Art. 13 before {deadline_year}."
                ),
            }
        )

    return {
        "article": "Art. 13",
        "status": status,
        "obligation_active": obligation_active,
        "deadline_year": deadline_year,
        "compliant_now": compliant_now,
        "compliant_at_deadline": compliant_at_deadline,
        "hvac_rated_output_kw": hvac_rated_output_kw,
        "applicable_threshold_kw": threshold_kw,
        "has_bacs": has_bacs,
        "has_automatic_hydronic_balancing": has_automatic_hydronic_balancing,
        "sri_assessment_mandatory": sri_mandatory,
    }


def _evaluate_solar_gate(
    *,
    building_category: BuildingCategory,
    assessment_year: int,
    useful_floor_area_m2: float,
    is_solar_ready: bool,
    has_solar_installation: bool,
    installed_solar_kwp: float,
    gaps: list[EpbdGapDict],
) -> SolarComplianceDict:
    is_new = building_category in _NEW_BUILDING_CATEGORIES
    solar_ready_required = is_new
    solar_install_required = False
    area_threshold: float | None = None
    install_deadline: int | None = None

    if building_category in ("new_public_non_residential", "new_non_residential"):
        if useful_floor_area_m2 > 250.0:
            solar_install_required = True
            area_threshold = 250.0
            install_deadline = 2026
    elif building_category == "existing_public_non_residential":
        if useful_floor_area_m2 > 2000.0:
            solar_install_required = True
            area_threshold = 2000.0
            install_deadline = 2027
        elif useful_floor_area_m2 > 750.0:
            solar_install_required = True
            area_threshold = 750.0
            install_deadline = 2028
        elif useful_floor_area_m2 > 250.0:
            solar_install_required = True
            area_threshold = 250.0
            install_deadline = 2030
    elif building_category == "major_renovation_non_residential":
        if useful_floor_area_m2 > 500.0:
            solar_install_required = True
            area_threshold = 500.0
            install_deadline = 2027
    elif building_category == "new_residential":
        solar_install_required = True
        area_threshold = 0.0
        install_deadline = 2029

    effective_solar_installed = has_solar_installation or installed_solar_kwp > 0.0
    effective_solar_ready = is_solar_ready or effective_solar_installed

    if not solar_ready_required and not solar_install_required:
        return {
            "article": "Art. 10",
            "status": "exempt",
            "obligation_active": False,
            "deadline_year": None,
            "compliant_now": True,
            "compliant_at_deadline": True,
            "useful_floor_area_m2": useful_floor_area_m2,
            "applicable_area_threshold_m2": None,
            "solar_ready_required": False,
            "is_solar_ready": effective_solar_ready,
            "solar_installation_required": False,
            "has_solar_installation": effective_solar_installed,
            "installed_solar_kwp": installed_solar_kwp,
        }

    # Solar-ready design mandate on new buildings begins in 2026
    ready_deadline = 2026 if solar_ready_required else None
    ready_active = ready_deadline is not None and assessment_year >= ready_deadline
    ready_missing = solar_ready_required and not effective_solar_ready

    install_active = (
        install_deadline is not None and assessment_year >= install_deadline
    )
    install_missing = solar_install_required and not effective_solar_installed

    active_deadlines = [d for d in (ready_deadline, install_deadline) if d is not None]
    earliest_deadline = min(active_deadlines) if active_deadlines else None
    any_obligation_active = ready_active or install_active

    if ready_missing:
        gaps.append(
            {
                "article": "Art. 10",
                "gate": "solar_ready",
                "severity": "mandatory_now" if ready_active else "upcoming",
                "deadline_year": ready_deadline,
                "message": (
                    f"New building ({building_category}) must be solar-ready "
                    f"(structural and electrical PV/solar-thermal readiness) by {ready_deadline}."
                ),
                "remediation": (
                    "Design roof structure, cable risers, and switchgear for "
                    "plug-and-play solar deployment."
                ),
            }
        )

    if install_missing:
        threshold_desc = (
            f"area {useful_floor_area_m2:.1f} m2 > {area_threshold:.0f} m2"
            if area_threshold is not None and area_threshold > 0.0
            else f"{building_category}"
        )
        gaps.append(
            {
                "article": "Art. 10",
                "gate": "solar_deployment",
                "severity": "mandatory_now" if install_active else "upcoming",
                "deadline_year": install_deadline,
                "message": (
                    f"Solar energy installation mandatory for {building_category} "
                    f"({threshold_desc}) by {install_deadline}."
                ),
                "remediation": (
                    f"Install rooftop PV or solar-thermal generation before {install_deadline}."
                ),
            }
        )

    non_compliant_now = (ready_missing and ready_active) or (
        install_missing and install_active
    )
    any_missing = ready_missing or install_missing

    if not any_missing:
        status: ComplianceStatus = "compliant"
    elif non_compliant_now:
        status = "non_compliant"
    else:
        status = "upcoming"

    return {
        "article": "Art. 10",
        "status": status,
        "obligation_active": any_obligation_active,
        "deadline_year": install_deadline
        if solar_install_required
        else earliest_deadline,
        "compliant_now": not non_compliant_now,
        "compliant_at_deadline": not any_missing,
        "useful_floor_area_m2": useful_floor_area_m2,
        "applicable_area_threshold_m2": area_threshold,
        "solar_ready_required": solar_ready_required,
        "is_solar_ready": effective_solar_ready,
        "solar_installation_required": solar_install_required,
        "has_solar_installation": effective_solar_installed,
        "installed_solar_kwp": installed_solar_kwp,
    }


def _evaluate_ev_gate(
    *,
    building_category: BuildingCategory,
    assessment_year: int,
    parking_spaces: int,
    ev_charging_points: int,
    ev_pre_cabled_spaces: int,
    ev_ducting_spaces: int,
    is_office_building: bool,
    gaps: list[EpbdGapDict],
) -> EvComplianceDict:
    effective_pre_cabled = max(ev_pre_cabled_spaces, ev_charging_points)
    effective_ducting_or_precabled = max(
        effective_pre_cabled,
        ev_pre_cabled_spaces + ev_ducting_spaces,
    )

    min_points = 0
    min_pre_cabled = 0
    min_ducting = 0
    deadline_year: int | None = None
    alternative_ducting_allowed = False

    if building_category in (
        "new_public_non_residential",
        "new_non_residential",
        "major_renovation_non_residential",
    ):
        if parking_spaces > 5:
            deadline_year = 2026
            divisor = 2 if is_office_building else 5
            min_points = math.ceil(parking_spaces / divisor)
            min_pre_cabled = math.ceil(parking_spaces * 0.5)
            min_ducting = parking_spaces
    elif building_category in (
        "existing_public_non_residential",
        "existing_non_residential",
    ):
        if parking_spaces > 20:
            deadline_year = 2027
            min_points = math.ceil(parking_spaces / 10)
            min_ducting = math.ceil(parking_spaces * 0.5)
            alternative_ducting_allowed = True
    elif building_category in ("new_residential", "major_renovation_residential"):
        if parking_spaces > 3:
            deadline_year = 2026
            min_points = 1 if building_category == "new_residential" else 0
            min_pre_cabled = math.ceil(parking_spaces * 0.5)
            min_ducting = parking_spaces

    if deadline_year is None:
        return {
            "article": "Art. 14",
            "status": "exempt",
            "obligation_active": False,
            "deadline_year": None,
            "compliant_now": True,
            "compliant_at_deadline": True,
            "parking_spaces": parking_spaces,
            "ev_charging_points": ev_charging_points,
            "min_charging_points_required": 0,
            "ev_pre_cabled_spaces": effective_pre_cabled,
            "min_pre_cabled_spaces_required": 0,
            "ev_ducting_or_precabled_spaces": effective_ducting_or_precabled,
            "min_ducting_spaces_required": 0,
            "alternative_ducting_satisfies_rule": False,
        }

    obligation_active = assessment_year >= deadline_year
    points_ok = ev_charging_points >= min_points
    pre_cabled_ok = effective_pre_cabled >= min_pre_cabled
    ducting_ok = effective_ducting_or_precabled >= min_ducting

    alternative_used = False
    if alternative_ducting_allowed:
        meets_rule = points_ok or ducting_ok
        alternative_used = (not points_ok) and ducting_ok
    else:
        meets_rule = points_ok and pre_cabled_ok and ducting_ok

    if meets_rule:
        status: ComplianceStatus = "compliant"
        compliant_now = True
        compliant_at_deadline = True
    elif obligation_active:
        status = "non_compliant"
        compliant_now = False
        compliant_at_deadline = False
    else:
        status = "upcoming"
        compliant_now = True
        compliant_at_deadline = False

    if not meets_rule:
        shortfalls: list[str] = []
        if not points_ok:
            shortfalls.append(
                f"{min_points - ev_charging_points} additional EV charging point(s) "
                f"(have {ev_charging_points}, need {min_points})"
            )
        if not alternative_ducting_allowed and not pre_cabled_ok:
            shortfalls.append(
                f"{min_pre_cabled - effective_pre_cabled} additional pre-cabled space(s) "
                f"(have {effective_pre_cabled}, need {min_pre_cabled})"
            )
        if not ducting_ok:
            shortfalls.append(
                f"ducting/pre-cabling for {min_ducting - effective_ducting_or_precabled} "
                f"more space(s) (have {effective_ducting_or_precabled}, need {min_ducting})"
            )
        joiner = " OR " if alternative_ducting_allowed else "; "
        gaps.append(
            {
                "article": "Art. 14",
                "gate": "ev_charging",
                "severity": "mandatory_now" if obligation_active else "upcoming",
                "deadline_year": deadline_year,
                "message": (
                    f"EV infrastructure gap for {building_category} with "
                    f"{parking_spaces} parking spaces (deadline {deadline_year}): "
                    f"{joiner.join(shortfalls)}."
                ),
                "remediation": (
                    f"Add {joiner.join(shortfalls)} to meet EPBD Art. 14 before {deadline_year}."
                ),
            }
        )

    return {
        "article": "Art. 14",
        "status": status,
        "obligation_active": obligation_active,
        "deadline_year": deadline_year,
        "compliant_now": compliant_now,
        "compliant_at_deadline": compliant_at_deadline,
        "parking_spaces": parking_spaces,
        "ev_charging_points": ev_charging_points,
        "min_charging_points_required": min_points,
        "ev_pre_cabled_spaces": effective_pre_cabled,
        "min_pre_cabled_spaces_required": min_pre_cabled,
        "ev_ducting_or_precabled_spaces": effective_ducting_or_precabled,
        "min_ducting_spaces_required": min_ducting,
        "alternative_ducting_satisfies_rule": alternative_used,
    }


def _evaluate_zeb_gate(
    *,
    country: str,
    building_category: BuildingCategory,
    building_type: BuildingType,
    assessment_year: int,
    on_site_fossil_co2_kg_per_m2_yr: float,
    total_primary_energy_kwh_per_m2_yr: float,
    custom_nzeb_threshold: float | None,
    custom_zeb_threshold: float | None,
    gaps: list[EpbdGapDict],
) -> ZebComplianceDict:
    nzeb_threshold: float | None
    if custom_zeb_threshold is not None:
        nzeb_threshold = custom_nzeb_threshold
        zeb_threshold = custom_zeb_threshold
    elif custom_nzeb_threshold is not None:
        nzeb_threshold = custom_nzeb_threshold
        zeb_threshold = custom_nzeb_threshold * _ZEB_REDUCTION_FACTOR
    else:
        country_table = _NZEB_PRIMARY_ENERGY_KWH_M2_YR.get(
            country,
            _NZEB_PRIMARY_ENERGY_KWH_M2_YR["EU_DEFAULT"],
        )
        nzeb_threshold = country_table[building_type]
        zeb_threshold = nzeb_threshold * _ZEB_REDUCTION_FACTOR

    if building_category == "new_public_non_residential":
        deadline_year: int = 2028
    elif building_category in ("new_non_residential", "new_residential"):
        deadline_year = 2030
    else:
        deadline_year = 2050

    obligation_active = assessment_year >= deadline_year
    zero_fossil = on_site_fossil_co2_kg_per_m2_yr == 0.0
    pe_excess = max(0.0, total_primary_energy_kwh_per_m2_yr - zeb_threshold)
    pe_within_limit = total_primary_energy_kwh_per_m2_yr <= zeb_threshold
    is_zeb = zero_fossil and pe_within_limit

    if is_zeb:
        status: ComplianceStatus = "compliant"
        compliant_now = True
        compliant_at_deadline = True
    elif obligation_active:
        status = "non_compliant"
        compliant_now = False
        compliant_at_deadline = False
    else:
        status = "upcoming"
        compliant_now = True
        compliant_at_deadline = False

    if not zero_fossil:
        gaps.append(
            {
                "article": "Art. 11",
                "gate": "zeb_fossil_emissions",
                "severity": "mandatory_now" if obligation_active else "upcoming",
                "deadline_year": deadline_year,
                "message": (
                    f"ZEB requires 0.0 kgCO2/m2/yr on-site fossil emissions "
                    f"(current: {on_site_fossil_co2_kg_per_m2_yr:.2f} kgCO2/m2/yr; "
                    f"deadline {deadline_year})."
                ),
                "remediation": (
                    "Decommission on-site fossil fuel boilers/burners and switch "
                    "to heat pumps or zero-emission district heating."
                ),
            }
        )
    if not pe_within_limit:
        gaps.append(
            {
                "article": "Art. 11",
                "gate": "zeb_primary_energy",
                "severity": "mandatory_now" if obligation_active else "upcoming",
                "deadline_year": deadline_year,
                "message": (
                    f"Total primary energy ({total_primary_energy_kwh_per_m2_yr:.2f} "
                    f"kWh/m2/yr) exceeds ZEB limit ({zeb_threshold:.2f} kWh/m2/yr) "
                    f"by {pe_excess:.2f} kWh/m2/yr (deadline {deadline_year})."
                ),
                "remediation": (
                    f"Reduce primary energy intensity by at least {pe_excess:.2f} "
                    f"kWh/m2/yr via deep envelope retrofit, HVAC/BACS optimization, "
                    f"or on-site renewable generation."
                ),
            }
        )

    return {
        "article": "Art. 11",
        "status": status,
        "obligation_active": obligation_active,
        "deadline_year": deadline_year,
        "compliant_now": compliant_now,
        "compliant_at_deadline": compliant_at_deadline,
        "on_site_fossil_co2_kg_per_m2_yr": on_site_fossil_co2_kg_per_m2_yr,
        "zero_onsite_fossil_co2": zero_fossil,
        "total_primary_energy_kwh_per_m2_yr": total_primary_energy_kwh_per_m2_yr,
        "nzeb_primary_energy_threshold_kwh_per_m2_yr": nzeb_threshold,
        "zeb_primary_energy_threshold_kwh_per_m2_yr": zeb_threshold,
        "primary_energy_within_limit": pe_within_limit,
        "primary_energy_excess_kwh_per_m2_yr": pe_excess,
        "is_zeb_compliant": is_zeb,
    }


def evaluate_epbd_compliance(params: Mapping[str, Any]) -> EpbdComplianceResult:
    """Evaluate EU Directive (EU) 2024/1275 compliance gates (Art. 10, 11, 13, 14).

    Args:
        params: Input dictionary supporting keys:
            - ``country``: ISO country code (default ``"NL"``).
            - ``building_category``: One of ``BUILDING_CATEGORIES``
              (default ``"existing_non_residential"``).
            - ``assessment_year``: Calendar year of assessment (default ``2026``).
            - ``useful_floor_area_m2``: Useful floor area in m^2 (> 0).
            - ``hvac_rated_output_kw``: Effective rated HVAC output in kW (>= 0).
            - ``has_bacs``: Whether compliant BACS is installed (default ``False``).
            - ``has_automatic_hydronic_balancing``: Whether automatic room/hydronic
              balancing is installed (default ``False``).
            - ``is_solar_ready``: Whether building is solar-ready (default ``False``).
            - ``has_solar_installation``: Whether solar PV/thermal is installed
              (default ``False``).
            - ``installed_solar_kwp``: Installed solar capacity in kWp (>= 0, default 0).
            - ``parking_spaces``: Number of parking spaces (>= 0, default 0).
            - ``ev_charging_points``: Installed EV recharging points (>= 0, default 0).
            - ``ev_pre_cabled_spaces``: Pre-cabled parking spaces (>= 0, default 0).
            - ``ev_ducting_spaces``: Additional ducted spaces (>= 0, default 0).
            - ``is_office_building``: Whether building is an office building for
              Art. 14(1)(a) 1-per-2 EV rule (default ``False``).
            - ``on_site_fossil_co2_kg_per_m2_yr``: Operational on-site fossil CO2
              emissions in kgCO2/m^2/yr (>= 0, default 0.0).
            - ``total_primary_energy_kwh_per_m2_yr``: Total primary energy demand
              in kWh/m^2/yr (>= 0).
            - ``nzeb_primary_energy_threshold_kwh_per_m2_yr``: Optional national
              NZEB benchmark override in kWh/m^2/yr (> 0).
            - ``zeb_primary_energy_threshold_kwh_per_m2_yr``: Optional direct ZEB
              threshold override in kWh/m^2/yr (> 0).

    Returns:
        Structured compliance report covering BACS, solar, EV, ZEB, gaps,
        and remediation actions.
    """
    cfg = _require_mapping(params, "params")
    country, _ = _resolve_country_and_zone(cfg.get("country", "NL"), None)
    building_category = _resolve_building_category(
        cfg.get("building_category", "existing_non_residential")
    )
    is_non_residential = building_category in _NON_RESIDENTIAL_CATEGORIES
    building_type: BuildingType = (
        "non_residential" if is_non_residential else "residential"
    )
    assessment_year = _require_int(
        cfg.get("assessment_year", 2026),
        "assessment_year",
        min_value=2020,
        max_value=2100,
    )
    useful_floor_area_m2 = _require_finite_float(
        cfg["useful_floor_area_m2"] if "useful_floor_area_m2" in cfg else 1000.0,
        "useful_floor_area_m2",
        min_value=0.0,
        strict_min=True,
    )
    hvac_rated_output_kw = _require_finite_float(
        cfg.get("hvac_rated_output_kw", 0.0),
        "hvac_rated_output_kw",
        min_value=0.0,
    )
    has_bacs = _require_bool(cfg.get("has_bacs", False), "has_bacs")
    has_balancing = _require_bool(
        cfg.get("has_automatic_hydronic_balancing", False),
        "has_automatic_hydronic_balancing",
    )
    is_solar_ready = _require_bool(cfg.get("is_solar_ready", False), "is_solar_ready")
    has_solar = _require_bool(
        cfg.get("has_solar_installation", False),
        "has_solar_installation",
    )
    installed_solar_kwp = _require_finite_float(
        cfg.get("installed_solar_kwp", 0.0),
        "installed_solar_kwp",
        min_value=0.0,
    )
    parking_spaces = _require_int(
        cfg.get("parking_spaces", 0),
        "parking_spaces",
        min_value=0,
    )
    ev_charging_points = _require_int(
        cfg.get("ev_charging_points", 0),
        "ev_charging_points",
        min_value=0,
    )
    ev_pre_cabled_spaces = _require_int(
        cfg.get("ev_pre_cabled_spaces", 0),
        "ev_pre_cabled_spaces",
        min_value=0,
    )
    ev_ducting_spaces = _require_int(
        cfg.get("ev_ducting_spaces", 0),
        "ev_ducting_spaces",
        min_value=0,
    )
    is_office_building = _require_bool(
        cfg.get("is_office_building", False),
        "is_office_building",
    )
    on_site_fossil_co2 = _require_finite_float(
        cfg.get("on_site_fossil_co2_kg_per_m2_yr", 0.0),
        "on_site_fossil_co2_kg_per_m2_yr",
        min_value=0.0,
    )
    total_primary_energy = _require_finite_float(
        cfg.get("total_primary_energy_kwh_per_m2_yr", 0.0),
        "total_primary_energy_kwh_per_m2_yr",
        min_value=0.0,
    )
    raw_nzeb = cfg.get("nzeb_primary_energy_threshold_kwh_per_m2_yr")
    custom_nzeb = (
        _require_finite_float(
            raw_nzeb,
            "nzeb_primary_energy_threshold_kwh_per_m2_yr",
            min_value=0.0,
            strict_min=True,
        )
        if raw_nzeb is not None
        else None
    )
    raw_zeb = cfg.get("zeb_primary_energy_threshold_kwh_per_m2_yr")
    custom_zeb = (
        _require_finite_float(
            raw_zeb,
            "zeb_primary_energy_threshold_kwh_per_m2_yr",
            min_value=0.0,
            strict_min=True,
        )
        if raw_zeb is not None
        else None
    )

    gaps: list[EpbdGapDict] = []
    bacs = _evaluate_bacs_gate(
        is_non_residential=is_non_residential,
        assessment_year=assessment_year,
        hvac_rated_output_kw=hvac_rated_output_kw,
        has_bacs=has_bacs,
        has_automatic_hydronic_balancing=has_balancing,
        gaps=gaps,
    )
    solar = _evaluate_solar_gate(
        building_category=building_category,
        assessment_year=assessment_year,
        useful_floor_area_m2=useful_floor_area_m2,
        is_solar_ready=is_solar_ready,
        has_solar_installation=has_solar,
        installed_solar_kwp=installed_solar_kwp,
        gaps=gaps,
    )
    ev = _evaluate_ev_gate(
        building_category=building_category,
        assessment_year=assessment_year,
        parking_spaces=parking_spaces,
        ev_charging_points=ev_charging_points,
        ev_pre_cabled_spaces=ev_pre_cabled_spaces,
        ev_ducting_spaces=ev_ducting_spaces,
        is_office_building=is_office_building,
        gaps=gaps,
    )
    zeb = _evaluate_zeb_gate(
        country=country,
        building_category=building_category,
        building_type=building_type,
        assessment_year=assessment_year,
        on_site_fossil_co2_kg_per_m2_yr=on_site_fossil_co2,
        total_primary_energy_kwh_per_m2_yr=total_primary_energy,
        custom_nzeb_threshold=custom_nzeb,
        custom_zeb_threshold=custom_zeb,
        gaps=gaps,
    )

    overall_compliant = (
        bacs["compliant_now"]
        and solar["compliant_now"]
        and ev["compliant_now"]
        and zeb["compliant_now"]
    )
    all_deadlines_met = (
        bacs["compliant_at_deadline"]
        and solar["compliant_at_deadline"]
        and ev["compliant_at_deadline"]
        and zeb["compliant_at_deadline"]
    )
    remediation_actions = [gap["remediation"] for gap in gaps]

    return {
        "country": country,
        "building_category": building_category,
        "building_type": building_type,
        "assessment_year": assessment_year,
        "overall_compliant": overall_compliant,
        "all_deadlines_met": all_deadlines_met,
        "bacs": bacs,
        "solar": solar,
        "ev_charging": ev,
        "zeb": zeb,
        "compliance_gaps": gaps,
        "remediation_actions": remediation_actions,
    }


# ---------------------------------------------------------------------------
# 3. Marginal-SRI-per-EUR Retrofit Upgrade Prioritization & Exact Knapsack
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _ValidatedPackage:
    package_id: str
    name: str
    capex_eur: float
    annual_energy_savings_eur: float
    # Only applicable upgrades that raise level above baseline:
    # tuple of (service_index, target_level)
    effective_upgrades: tuple[tuple[int, int], ...]
    applicable: bool


def _precompute_service_level_deltas(
    catalogue: Mapping[str, _SriServiceSpec],
    resolved_states: Mapping[str, tuple[bool, int]],
    baseline_result: SriScoreResult,
) -> tuple[list[str], list[tuple[float, ...]], list[int]]:
    """Precompute exact linear SRI delta for setting each applicable service to level l.

    Because applicability (and therefore denominators and normalized weights) is
    fixed across retrofit upgrades to applicable services, every service's level
    contribution to ``sri_pct`` is strictly additive across services.
    """
    applicable_sids = [sid for sid in catalogue if resolved_states[sid][0]]
    # Reconstruct exact effective criterion weights matching _evaluate_sri_resolved
    active_pillars: list[SriPillar] = [
        p for p in SRI_PILLARS if baseline_result["pillar_scores_pct"][p] is not None
    ]
    n_active_pillars = float(len(active_pillars))
    eff_crit_w: dict[SriImpactCriterion, float] = {c: 0.0 for c in SRI_IMPACT_CRITERIA}
    for pillar in active_pillars:
        cw_map = SRI_PILLAR_CRITERIA_WEIGHTS[pillar]
        active_cs = [
            (c, w)
            for c, w in cw_map.items()
            if baseline_result["impact_scores_pct"][c] is not None and w > 0.0
        ]
        w_sum = math.fsum(w for _, w in active_cs)
        for c, w in active_cs:
            eff_crit_w[c] = (w / w_sum) / n_active_pillars

    # Recompute exact domain max totals per (domain, criterion)
    domain_max_totals: dict[tuple[SriDomain, SriImpactCriterion], float] = {}
    for d in SRI_DOMAINS:
        for i, c in enumerate(SRI_IMPACT_CRITERIA):
            domain_max_totals[(d, c)] = math.fsum(
                float(catalogue[sid].level_scores[catalogue[sid].max_level][i])
                for sid in applicable_sids
                if catalogue[sid].domain == d
            )

    norm_w = baseline_result["normalized_weights"]
    level_deltas: list[tuple[float, ...]] = []
    base_levels: list[int] = []

    for sid in applicable_sids:
        spec = catalogue[sid]
        base_lvl = resolved_states[sid][1]
        base_levels.append(base_lvl)
        base_row = spec.level_scores[base_lvl]
        deltas_for_sid: list[float] = []
        for lvl in range(spec.max_level + 1):
            row = spec.level_scores[lvl]
            terms: list[float] = []
            for i, c in enumerate(SRI_IMPACT_CRITERIA):
                denom = domain_max_totals[(spec.domain, c)]
                if denom <= 0.0:
                    continue
                w_total = eff_crit_w[c] * norm_w[c][spec.domain]
                if w_total <= 0.0:
                    continue
                diff = float(row[i] - base_row[i])
                if diff != 0.0:
                    terms.append(w_total * (diff / denom) * 100.0)
            deltas_for_sid.append(math.fsum(terms))
        level_deltas.append(tuple(deltas_for_sid))

    return applicable_sids, level_deltas, base_levels


def _is_better_subset(
    gain_a: float,
    cost_a: float,
    ids_a: tuple[str, ...],
    gain_b: float,
    cost_b: float,
    ids_b: tuple[str, ...],
) -> bool:
    """Deterministic total order: max gain -> min cost -> min count -> lex ids."""
    if gain_a > gain_b + _TIE_TOL_SRI:
        return True
    if gain_b > gain_a + _TIE_TOL_SRI:
        return False
    if cost_a < cost_b - _TIE_TOL_COST:
        return True
    if cost_b < cost_a - _TIE_TOL_COST:
        return False
    if len(ids_a) != len(ids_b):
        return len(ids_a) < len(ids_b)
    return ids_a < ids_b


def _fractional_upper_bound(
    packages: Sequence[_ValidatedPackage],
    start_idx: int,
    rem_budget: float,
    cur_levels: list[int],
    level_deltas: Sequence[tuple[float, ...]],
) -> float:
    """Admissible upper bound on extra SRI gain from packages[start_idx:]."""
    items: list[tuple[float, float, float]] = []  # (ratio, gain, cost)
    zero_cost_gains: list[float] = []

    for idx in range(start_idx, len(packages)):
        pkg = packages[idx]
        if pkg.capex_eur > rem_budget + _TIE_TOL_COST:
            continue
        marginal_terms: list[float] = []
        for s_idx, tgt_lvl in pkg.effective_upgrades:
            cur_lvl = cur_levels[s_idx]
            if tgt_lvl > cur_lvl:
                marginal_terms.append(
                    level_deltas[s_idx][tgt_lvl] - level_deltas[s_idx][cur_lvl]
                )
        m_gain = math.fsum(marginal_terms)
        if m_gain <= 0.0:
            continue
        if pkg.capex_eur == 0.0:
            zero_cost_gains.append(m_gain)
        else:
            items.append((m_gain / pkg.capex_eur, m_gain, pkg.capex_eur))

    items.sort(key=lambda item: item[0], reverse=True)
    bound_terms = list(zero_cost_gains)
    budget_left = rem_budget
    for _, gain, cost in items:
        if budget_left <= 0.0:
            break
        if cost <= budget_left:
            bound_terms.append(gain)
            budget_left -= cost
        else:
            bound_terms.append(gain * (budget_left / cost))
            budget_left = 0.0
    return math.fsum(bound_terms)


def _solve_knapsack_exact(
    packages: Sequence[_ValidatedPackage],
    budget_eur: float,
    base_levels: Sequence[int],
    level_deltas: Sequence[tuple[float, ...]],
) -> tuple[list[int], float, float]:
    """Exact branch-and-bound solver maximizing delta_sri_pct within budget."""
    n = len(packages)
    if n == 0:
        return [], 0.0, 0.0

    # Order packages by standalone density descending to find strong incumbents fast
    standalone_scores: list[tuple[float, float, int]] = []
    for idx, pkg in enumerate(packages):
        gain = math.fsum(
            level_deltas[s_idx][tgt] - level_deltas[s_idx][base_levels[s_idx]]
            for s_idx, tgt in pkg.effective_upgrades
        )
        density = (
            math.inf
            if pkg.capex_eur == 0.0 and gain > 0.0
            else (gain / pkg.capex_eur if pkg.capex_eur > 0.0 else 0.0)
        )
        standalone_scores.append((density, gain, idx))
    standalone_scores.sort(key=lambda item: (item[0], item[1]), reverse=True)
    order = [idx for _, _, idx in standalone_scores]
    ordered_pkgs = [packages[idx] for idx in order]

    best_gain = 0.0
    best_cost = 0.0
    best_ids: tuple[str, ...] = ()
    best_orig_indices: list[int] = []

    cur_levels = list(base_levels)
    chosen_ord: list[int] = []

    def dfs(pos: int, cur_cost: float, cur_gain: float) -> None:
        nonlocal best_gain, best_cost, best_ids, best_orig_indices

        if pos == n:
            orig_idxs = [order[i] for i in chosen_ord]
            ids_sorted = tuple(sorted(packages[i].package_id for i in orig_idxs))
            if _is_better_subset(
                cur_gain, cur_cost, ids_sorted, best_gain, best_cost, best_ids
            ):
                best_gain = cur_gain
                best_cost = cur_cost
                best_ids = ids_sorted
                best_orig_indices = orig_idxs
            return

        rem_budget = budget_eur - cur_cost
        ub = _fractional_upper_bound(
            ordered_pkgs, pos, rem_budget, cur_levels, level_deltas
        )
        if cur_gain + ub < best_gain - _TIE_TOL_SRI:
            return

        pkg = ordered_pkgs[pos]
        # Branch 1: Include package if affordable and yields positive gain or zero-cost gain
        if cur_cost + pkg.capex_eur <= budget_eur + _TIE_TOL_COST:
            changes: list[tuple[int, int]] = []
            gain_terms: list[float] = []
            for s_idx, tgt_lvl in pkg.effective_upgrades:
                prev_lvl = cur_levels[s_idx]
                if tgt_lvl > prev_lvl:
                    changes.append((s_idx, prev_lvl))
                    gain_terms.append(
                        level_deltas[s_idx][tgt_lvl] - level_deltas[s_idx][prev_lvl]
                    )
                    cur_levels[s_idx] = tgt_lvl
            added_gain = math.fsum(gain_terms)
            # Skipping a strictly dominated zero-gain inclusion preserves optimality
            # because fewer packages / lower cost strictly wins tie-breaks.
            if added_gain > _TIE_TOL_SRI:
                chosen_ord.append(pos)
                dfs(
                    pos + 1,
                    math.fsum((cur_cost, pkg.capex_eur)),
                    math.fsum((cur_gain, added_gain)),
                )
                chosen_ord.pop()
            for s_idx, prev_lvl in changes:
                cur_levels[s_idx] = prev_lvl

        # Branch 2: Exclude package
        dfs(pos + 1, cur_cost, cur_gain)

    dfs(0, 0.0, 0.0)
    best_orig_indices.sort()
    return best_orig_indices, best_gain, best_cost


def _solve_knapsack_greedy_with_singleton(
    packages: Sequence[_ValidatedPackage],
    budget_eur: float,
    base_levels: Sequence[int],
    level_deltas: Sequence[tuple[float, ...]],
) -> tuple[list[int], float, float]:
    """(1/2)-approximation dynamic greedy knapsack vs best affordable singleton."""
    # Candidate 1: Dynamic marginal-density greedy
    cur_levels = list(base_levels)
    remaining = set(range(len(packages)))
    greedy_indices: list[int] = []
    greedy_cost = 0.0
    greedy_gain = 0.0

    while remaining:
        best_choice: int | None = None
        best_ratio = -1.0
        best_m_gain = 0.0
        best_capex = math.inf
        best_pid = ""

        for idx in sorted(remaining):
            pkg = packages[idx]
            if greedy_cost + pkg.capex_eur > budget_eur + _TIE_TOL_COST:
                continue
            m_gain = math.fsum(
                level_deltas[s_idx][tgt] - level_deltas[s_idx][cur_levels[s_idx]]
                for s_idx, tgt in pkg.effective_upgrades
                if tgt > cur_levels[s_idx]
            )
            if m_gain <= _TIE_TOL_SRI:
                continue
            ratio = math.inf if pkg.capex_eur == 0.0 else (m_gain / pkg.capex_eur)
            is_better = False
            if best_choice is None:
                is_better = True
            elif ratio > best_ratio + _TIE_TOL_SRI:
                is_better = True
            elif abs(ratio - best_ratio) <= _TIE_TOL_SRI:
                if m_gain > best_m_gain + _TIE_TOL_SRI:
                    is_better = True
                elif abs(m_gain - best_m_gain) <= _TIE_TOL_SRI:
                    if pkg.capex_eur < best_capex - _TIE_TOL_COST:
                        is_better = True
                    elif (
                        abs(pkg.capex_eur - best_capex) <= _TIE_TOL_COST
                        and pkg.package_id < best_pid
                    ):
                        is_better = True
            if is_better:
                best_choice = idx
                best_ratio = ratio
                best_m_gain = m_gain
                best_capex = pkg.capex_eur
                best_pid = pkg.package_id

        if best_choice is None:
            break
        chosen_pkg = packages[best_choice]
        for s_idx, tgt in chosen_pkg.effective_upgrades:
            if tgt > cur_levels[s_idx]:
                cur_levels[s_idx] = tgt
        greedy_indices.append(best_choice)
        greedy_cost = math.fsum((greedy_cost, chosen_pkg.capex_eur))
        greedy_gain = math.fsum((greedy_gain, best_m_gain))
        remaining.remove(best_choice)

    # Candidate 2: Best single affordable package
    single_indices: list[int] = []
    single_gain = 0.0
    single_cost = 0.0
    single_ids: tuple[str, ...] = ()
    for idx, pkg in enumerate(packages):
        if pkg.capex_eur > budget_eur + _TIE_TOL_COST:
            continue
        gain = math.fsum(
            level_deltas[s_idx][tgt] - level_deltas[s_idx][base_levels[s_idx]]
            for s_idx, tgt in pkg.effective_upgrades
        )
        if gain <= _TIE_TOL_SRI:
            continue
        if _is_better_subset(
            gain,
            pkg.capex_eur,
            (pkg.package_id,),
            single_gain,
            single_cost,
            single_ids,
        ):
            single_indices = [idx]
            single_gain = gain
            single_cost = pkg.capex_eur
            single_ids = (pkg.package_id,)

    greedy_ids = tuple(sorted(packages[i].package_id for i in greedy_indices))
    if _is_better_subset(
        single_gain,
        single_cost,
        single_ids,
        greedy_gain,
        greedy_cost,
        greedy_ids,
    ):
        return single_indices, single_gain, single_cost
    greedy_indices.sort()
    return greedy_indices, greedy_gain, greedy_cost


def optimize_sri_retrofits(params: Mapping[str, Any]) -> RetrofitOptimizationResult:
    """Rank smart-building upgrade packages by marginal SRI/EUR and optimize within budget.

    Args:
        params: Input dictionary supporting:
            - ``baseline``: Baseline SRI input dict (same schema as
              ``calculate_sri_score``).
            - ``packages``: Sequence of upgrade package dicts, each with:
              ``package_id`` (str), ``service_upgrades`` (mapping ``service_id -> int``),
              ``capex_eur`` (float >= 0), ``annual_energy_savings_eur`` (float >= 0,
              default 0.0), and optional ``name`` (str).
            - ``budget_eur``: Optional capital budget in EUR (>= 0). When provided,
              selects the subset maximizing ``delta_sri_pct`` within budget using
              exact branch-and-bound for <=24 packages (or greedy-with-best-singleton
              fallback for >24 packages).

    Returns:
        Dictionary with ranked package metrics and optional optimal portfolio.
    """
    cfg = _require_mapping(params, "params")
    baseline_cfg = _require_mapping(cfg.get("baseline", {}), "baseline")

    method = _resolve_method(baseline_cfg.get("method", "A"))
    country, climate_zone = _resolve_country_and_zone(
        baseline_cfg.get("country", "NL"),
        baseline_cfg.get("climate_zone"),
    )
    building_type = _resolve_building_type(
        baseline_cfg.get("building_type", "non_residential")
    )
    catalogue = _resolve_catalogue(method)
    weight_matrix = _build_weight_matrix(
        climate_zone,
        building_type,
        baseline_cfg.get("custom_domain_weights"),
    )
    resolved_states, _ = _resolve_service_states(
        catalogue,
        baseline_cfg.get("service_states"),
        baseline_cfg.get("excluded_domains"),
    )
    baseline_sri = _evaluate_sri_resolved(
        method=method,
        country=country,
        climate_zone=climate_zone,
        building_type=building_type,
        catalogue=catalogue,
        resolved_states=resolved_states,
        weight_matrix=weight_matrix,
    )

    raw_packages = cfg.get("packages")
    if isinstance(raw_packages, (str, bytes)) or not isinstance(raw_packages, Sequence):
        raise ValueError("'packages' must be a sequence of upgrade package mappings.")

    raw_budget = cfg.get("budget_eur")
    budget_eur = (
        _require_finite_float(raw_budget, "budget_eur", min_value=0.0)
        if raw_budget is not None
        else None
    )

    applicable_sids, level_deltas, base_levels = _precompute_service_level_deltas(
        catalogue, resolved_states, baseline_sri
    )
    sid_to_index = {sid: idx for idx, sid in enumerate(applicable_sids)}

    validated_packages: list[_ValidatedPackage] = []
    seen_ids: set[str] = set()
    for p_idx, raw_pkg in enumerate(raw_packages):
        pkg_map = _require_mapping(raw_pkg, f"packages[{p_idx}]")
        package_id = _require_non_empty_str(
            pkg_map.get("package_id"), f"packages[{p_idx}]['package_id']"
        )
        if package_id in seen_ids:
            raise ValueError(f"Duplicate package_id in 'packages': {package_id!r}.")
        seen_ids.add(package_id)

        name_raw = pkg_map.get("name", package_id)
        name = _require_non_empty_str(name_raw, f"packages[{p_idx}]['name']")
        capex_eur = _require_finite_float(
            pkg_map.get("capex_eur"),
            f"packages[{p_idx}]['capex_eur']",
            min_value=0.0,
        )
        annual_savings = _require_finite_float(
            pkg_map.get("annual_energy_savings_eur", 0.0),
            f"packages[{p_idx}]['annual_energy_savings_eur']",
            min_value=0.0,
        )
        upgrades_map = _require_mapping(
            pkg_map.get("service_upgrades"),
            f"packages[{p_idx}]['service_upgrades']",
        )
        if not upgrades_map:
            raise ValueError(
                f"packages[{p_idx}]['service_upgrades'] must be non-empty."
            )

        effective_upgrades: list[tuple[int, int]] = []
        any_applicable = False
        for raw_sid, raw_lvl in upgrades_map.items():
            if not isinstance(raw_sid, str) or raw_sid not in catalogue:
                if isinstance(raw_sid, str) and raw_sid in _CATALOGUE_B:
                    raise ValueError(
                        f"Upgrade service {raw_sid!r} in package {package_id!r} "
                        f"requires method='B'."
                    )
                raise ValueError(
                    f"Unknown service_id {raw_sid!r} in package {package_id!r}."
                )
            spec = catalogue[raw_sid]
            tgt_lvl = _require_int(
                raw_lvl,
                f"packages[{p_idx}]['service_upgrades'][{raw_sid!r}]",
                min_value=0,
                max_value=spec.max_level,
            )
            if raw_sid in sid_to_index:
                any_applicable = True
                s_idx = sid_to_index[raw_sid]
                if tgt_lvl > base_levels[s_idx]:
                    effective_upgrades.append((s_idx, tgt_lvl))

        validated_packages.append(
            _ValidatedPackage(
                package_id=package_id,
                name=name,
                capex_eur=capex_eur,
                annual_energy_savings_eur=annual_savings,
                effective_upgrades=tuple(effective_upgrades),
                applicable=any_applicable,
            )
        )

    # Optimize subset selection when budget_eur is provided
    selected_index_set: set[int] = set()
    optimal_portfolio: RetrofitPortfolioDict | None = None
    optimizer_method: OptimizerMethod = "ranking_only"

    if budget_eur is not None:
        if len(validated_packages) <= _EXACT_KNAPSACK_MAX_PACKAGES:
            optimizer_method = "exact_branch_and_bound"
            chosen_idxs, _, _ = _solve_knapsack_exact(
                validated_packages, budget_eur, base_levels, level_deltas
            )
        else:
            optimizer_method = "greedy_with_best_singleton"
            chosen_idxs, _, _ = _solve_knapsack_greedy_with_singleton(
                validated_packages, budget_eur, base_levels, level_deltas
            )

        selected_index_set = set(chosen_idxs)
        selected_pkgs = [validated_packages[i] for i in chosen_idxs]

        # Re-evaluate combined state directly through _evaluate_sri_resolved
        # for exact end-to-end fidelity.
        combined_states: dict[str, tuple[bool, int]] = dict(resolved_states)
        for pkg in selected_pkgs:
            for s_idx, tgt_lvl in pkg.effective_upgrades:
                sid = applicable_sids[s_idx]
                app, cur_lvl = combined_states[sid]
                if tgt_lvl > cur_lvl:
                    combined_states[sid] = (app, tgt_lvl)

        post_sri = _evaluate_sri_resolved(
            method=method,
            country=country,
            climate_zone=climate_zone,
            building_type=building_type,
            catalogue=catalogue,
            resolved_states=combined_states,
            weight_matrix=weight_matrix,
        )
        total_capex = math.fsum(p.capex_eur for p in selected_pkgs)
        total_savings = math.fsum(p.annual_energy_savings_eur for p in selected_pkgs)
        delta_sri = max(0.0, post_sri["sri_pct"] - baseline_sri["sri_pct"])
        portfolio_payback: float | None
        if total_capex == 0.0:
            portfolio_payback = 0.0
        elif total_savings > 0.0:
            portfolio_payback = total_capex / total_savings
        else:
            portfolio_payback = None

        portfolio_pts_per_1k = (
            (delta_sri / total_capex) * 1000.0 if total_capex > 0.0 else None
        )
        optimal_portfolio = {
            "budget_eur": budget_eur,
            "selected_package_ids": [p.package_id for p in selected_pkgs],
            "total_capex_eur": total_capex,
            "remaining_budget_eur": max(0.0, budget_eur - total_capex),
            "total_annual_energy_savings_eur": total_savings,
            "portfolio_simple_payback_years": portfolio_payback,
            "baseline_sri_pct": baseline_sri["sri_pct"],
            "post_retrofit_sri_pct": post_sri["sri_pct"],
            "delta_sri_pct": delta_sri,
            "baseline_sri_class": baseline_sri["sri_class"],
            "post_retrofit_sri_class": post_sri["sri_class"],
            "portfolio_sri_points_per_1000_eur": portfolio_pts_per_1k,
            "post_retrofit_sri": post_sri,
        }

    # Evaluate and rank every standalone package
    evaluations: list[RetrofitPackageEvaluationDict] = []
    for idx, pkg in enumerate(validated_packages):
        pkg_states = dict(resolved_states)
        for s_idx, tgt_lvl in pkg.effective_upgrades:
            sid = applicable_sids[s_idx]
            app, cur_lvl = pkg_states[sid]
            if tgt_lvl > cur_lvl:
                pkg_states[sid] = (app, tgt_lvl)
        pkg_sri = _evaluate_sri_resolved(
            method=method,
            country=country,
            climate_zone=climate_zone,
            building_type=building_type,
            catalogue=catalogue,
            resolved_states=pkg_states,
            weight_matrix=weight_matrix,
        )
        delta_pkg = max(0.0, pkg_sri["sri_pct"] - baseline_sri["sri_pct"])
        pts_per_1k = (
            (delta_pkg / pkg.capex_eur) * 1000.0 if pkg.capex_eur > 0.0 else None
        )
        payback: float | None
        if pkg.capex_eur == 0.0:
            payback = 0.0
        elif pkg.annual_energy_savings_eur > 0.0:
            payback = pkg.capex_eur / pkg.annual_energy_savings_eur
        else:
            payback = None

        evaluations.append(
            {
                "package_id": pkg.package_id,
                "name": pkg.name,
                "capex_eur": pkg.capex_eur,
                "annual_energy_savings_eur": pkg.annual_energy_savings_eur,
                "delta_sri_pct": delta_pkg,
                "post_upgrade_sri_pct": pkg_sri["sri_pct"],
                "post_upgrade_sri_class": pkg_sri["sri_class"],
                "sri_points_per_1000_eur": pts_per_1k,
                "simple_payback_years": payback,
                "applicable": pkg.applicable,
                "selected": idx in selected_index_set,
            }
        )

    def _rank_key(
        item: RetrofitPackageEvaluationDict,
    ) -> tuple[float, float, float, str]:
        pts = item["sri_points_per_1000_eur"]
        if pts is None:
            eff_score = math.inf if item["delta_sri_pct"] > 0.0 else -1.0
        else:
            eff_score = pts
        return (
            -eff_score,
            -item["delta_sri_pct"],
            item["capex_eur"],
            item["package_id"],
        )

    evaluations.sort(key=_rank_key)

    return {
        "optimizer_method": optimizer_method,
        "baseline_sri_pct": baseline_sri["sri_pct"],
        "baseline_sri_class": baseline_sri["sri_class"],
        "ranked_packages": evaluations,
        "optimal_portfolio": optimal_portfolio,
    }


# ---------------------------------------------------------------------------
# 4. Combined End-to-End Assessment Entry Point
# ---------------------------------------------------------------------------


def _infer_bacs_flags_from_sri(sri_result: SriScoreResult) -> tuple[bool, bool]:
    services = sri_result["services"]
    mc4 = services.get("MC-4")
    mc13 = services.get("MC-13")
    mc30 = services.get("MC-30")
    has_bacs = (
        mc4 is not None
        and mc4["applicable"]
        and mc4["level"] >= 2
        and mc13 is not None
        and mc13["applicable"]
        and mc13["level"] >= 2
        and mc30 is not None
        and mc30["applicable"]
        and mc30["level"] >= 1
    )
    h1a = services.get("H-1a")
    h1d = services.get("H-1d")
    has_balancing = (
        h1a is not None
        and h1a["applicable"]
        and h1a["level"] >= 2
        and h1d is not None
        and h1d["applicable"]
        and h1d["level"] >= 2
    )
    return has_bacs, has_balancing


def calculate_epbd_sri_assessment(params: Mapping[str, Any]) -> EpbdSriAssessmentResult:
    """Run an integrated EU EPBD 2024/1275 SRI, compliance, and retrofit assessment.

    Args:
        params: Input dictionary with:
            - ``sri``: Mapping passed to ``calculate_sri_score`` (required).
            - ``epbd_compliance``: Optional mapping passed to
              ``evaluate_epbd_compliance``. If ``country`` is omitted, inherits
              from ``sri``; if ``has_bacs`` or ``has_automatic_hydronic_balancing``
              are omitted, they are inferred from the SRI monitoring/control and
              heating service levels.
            - ``retrofits``: Optional mapping with ``packages`` and optional
              ``budget_eur`` evaluated against the ``sri`` baseline.

    Returns:
        Combined assessment dict with ``sri``, ``epbd_compliance``,
        ``retrofit_optimization``, and executive ``summary``.
    """
    cfg = _require_mapping(params, "params")
    if "sri" not in cfg:
        raise ValueError("'params' must include an 'sri' configuration mapping.")
    sri_cfg = _require_mapping(cfg["sri"], "sri")
    sri_result = calculate_sri_score(sri_cfg)

    epbd_result: EpbdComplianceResult | None = None
    if cfg.get("epbd_compliance") is not None:
        epbd_cfg_in = _require_mapping(cfg["epbd_compliance"], "epbd_compliance")
        epbd_cfg = dict(epbd_cfg_in)
        if "country" not in epbd_cfg:
            epbd_cfg["country"] = sri_result["country"]
        inferred_bacs, inferred_balancing = _infer_bacs_flags_from_sri(sri_result)
        if "has_bacs" not in epbd_cfg:
            epbd_cfg["has_bacs"] = inferred_bacs
        if "has_automatic_hydronic_balancing" not in epbd_cfg:
            epbd_cfg["has_automatic_hydronic_balancing"] = inferred_balancing
        epbd_result = evaluate_epbd_compliance(epbd_cfg)

    retrofit_result: RetrofitOptimizationResult | None = None
    if cfg.get("retrofits") is not None:
        retro_cfg_in = _require_mapping(cfg["retrofits"], "retrofits")
        retro_cfg: dict[str, Any] = {
            "baseline": sri_cfg,
            "packages": retro_cfg_in.get("packages"),
        }
        if "budget_eur" in retro_cfg_in:
            retro_cfg["budget_eur"] = retro_cfg_in["budget_eur"]
        retrofit_result = optimize_sri_retrofits(retro_cfg)

    recommended_ids: list[str] = []
    post_sri_pct: float | None = None
    post_sri_class: SriClass | None = None
    if retrofit_result is not None:
        portfolio = retrofit_result["optimal_portfolio"]
        if portfolio is not None:
            recommended_ids = list(portfolio["selected_package_ids"])
            post_sri_pct = portfolio["post_retrofit_sri_pct"]
            post_sri_class = portfolio["post_retrofit_sri_class"]
        elif retrofit_result["ranked_packages"]:
            top_pkg = retrofit_result["ranked_packages"][0]
            if top_pkg["delta_sri_pct"] > 0.0:
                recommended_ids = [top_pkg["package_id"]]
                post_sri_pct = top_pkg["post_upgrade_sri_pct"]
                post_sri_class = top_pkg["post_upgrade_sri_class"]

    return {
        "sri": sri_result,
        "epbd_compliance": epbd_result,
        "retrofit_optimization": retrofit_result,
        "summary": {
            "sri_pct": sri_result["sri_pct"],
            "sri_class": sri_result["sri_class"],
            "epbd_overall_compliant": (
                epbd_result["overall_compliant"] if epbd_result is not None else None
            ),
            "recommended_retrofit_ids": recommended_ids,
            "post_retrofit_sri_pct": post_sri_pct,
            "post_retrofit_sri_class": post_sri_class,
        },
    }
