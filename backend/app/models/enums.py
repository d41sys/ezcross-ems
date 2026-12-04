import enum


class Role(enum.StrEnum):
    PROSUMER = "PROSUMER"
    AGGREGATOR = "AGGREGATOR"
    OPERATOR = "OPERATOR"
    ADMIN = "ADMIN"


class Country(enum.StrEnum):
    NL = "NL"
    SE = "SE"
    BE = "BE"


class EnvironmentType(enum.StrEnum):
    BUILDING = "BUILDING"
    LEC = "LEC"


class EnvironmentStatus(enum.StrEnum):
    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"


class AssetType(enum.StrEnum):
    SOLAR_PV = "SOLAR_PV"
    BATTERY = "BATTERY"
    EV_CHARGER = "EV_CHARGER"
    HEAT_PUMP = "HEAT_PUMP"
    CHP = "CHP"
    BOILER = "BOILER"
    SOLAR_THERMAL = "SOLAR_THERMAL"


class BuildingType(enum.StrEnum):
    RESIDENTIAL = "RESIDENTIAL"
    OFFICE = "OFFICE"
    SCHOOL = "SCHOOL"
    RETAIL = "RETAIL"
    HOTEL = "HOTEL"
    WAREHOUSE = "WAREHOUSE"
    PRODUCTION = "PRODUCTION"
    MIXED = "MIXED"


class DemandType(enum.StrEnum):
    SPACE_HEATING = "SPACE_HEATING"
    DHW = "DHW"
    SPACE_COOLING = "SPACE_COOLING"
    ELECTRICITY = "ELECTRICITY"
    E_MOBILITY = "E_MOBILITY"


class MarketServiceType(enum.StrEnum):
    DAY_AHEAD = "DAY_AHEAD"
    INTRADAY = "INTRADAY"
    BALANCING = "BALANCING"
    FREQUENCY = "FREQUENCY"
    CONGESTION = "CONGESTION"
    DEMAND_MANAGEMENT = "DEMAND_MANAGEMENT"


class ScenarioStrategy(enum.StrEnum):
    SELF_CONSUMPTION = "SELF_CONSUMPTION"
    MARKET_MAXIMIZER = "MARKET_MAXIMIZER"
    BALANCED = "BALANCED"


class SimulationStatus(enum.StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class SimulationScope(enum.StrEnum):
    BUILDING = "BUILDING"
    LEC = "LEC"
    NETWORK = "NETWORK"


class AlgorithmType(enum.StrEnum):
    RULE_BASED = "RULE_BASED"
    MILP = "MILP"
    MPC = "MPC"
    SAC = "SAC"
    PPO = "PPO"
    DISTRICT_MILP = "DISTRICT_MILP"
    DAY_AHEAD_AGGREGATOR = "DAY_AHEAD_AGGREGATOR"
    QMIX = "QMIX"
    HYBRID_MILP = "HYBRID_MILP"
    AUTO = "AUTO"


class ProfileKind(enum.StrEnum):
    DEMAND = "demand"
    PV = "pv"


class ComparisonStatus(enum.StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class WorkspaceRole(enum.StrEnum):
    OWNER = "OWNER"
    ADMIN = "ADMIN"
    MEMBER = "MEMBER"
    VIEWER = "VIEWER"


class InviteStatus(enum.StrEnum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    EXPIRED = "EXPIRED"


class FileType(enum.StrEnum):
    CSV = "CSV"
    EXCEL = "EXCEL"
    JSON = "JSON"


class DatasetCategory(enum.StrEnum):
    DEMAND = "DEMAND"
    PV = "PV"
    WEATHER = "WEATHER"
    TARIFF = "TARIFF"
    OTHER = "OTHER"


class ReferenceType(enum.StrEnum):
    PAPER = "PAPER"
    REPORT = "REPORT"
    LINK = "LINK"
    NOTE = "NOTE"


class ExperimentStatus(enum.StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


# ---------------------------------------------------------------------------
# Agent runtime enums
# ---------------------------------------------------------------------------


class AgentConversationState(enum.StrEnum):
    COLLECTING = "collecting"
    PLANNING = "planning"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    ARCHIVED = "archived"


class AgentPlanState(enum.StrEnum):
    COLLECTING = "collecting"
    VALID = "valid"
    PROPOSED = "proposed"
    APPROVED = "approved"
    SUPERSEDED = "superseded"
    REVOKED = "revoked"


class AgentRunState(enum.StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SpecialistTaskState(enum.StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    RETRYING = "retrying"
    CONSUMED = "consumed"


class ExplanationArtifactStatus(enum.StrEnum):
    QUEUED = "queued"
    COMPUTING = "computing"
    READY = "ready"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


class CounterfactualProposalState(enum.StrEnum):
    DRAFT = "draft"
    VALID = "valid"
    PROPOSED = "proposed"
    APPROVED = "approved"
    SUPERSEDED = "superseded"
    REVOKED = "revoked"
