# DigiRES Data Model

## Entity Relationship Diagram

```
User 1──* Project 1──* Asset
                  1──* Building 1──* DemandProfile
                  1──* Scenario 1──* Revenue
                  1──* FlexibilityEstimate

MarketService (reference, seed data)
DemoSite (reference, seed data)
```

## Enums

```python
class Role(str, Enum):
    PROSUMER = "PROSUMER"
    AGGREGATOR = "AGGREGATOR"
    OPERATOR = "OPERATOR"
    ADMIN = "ADMIN"

class Country(str, Enum):
    NL = "NL"
    SE = "SE"
    BE = "BE"

class ProjectType(str, Enum):
    DISTRICT = "DISTRICT"          # Multiple buildings + heating network
    SINGLE_BUILDING = "SINGLE_BUILDING"
    ENERGY_HUB = "ENERGY_HUB"     # Custom load profiles, no buildings

class AssetType(str, Enum):
    SOLAR_PV = "SOLAR_PV"
    BATTERY = "BATTERY"
    EV_CHARGER = "EV_CHARGER"
    HEAT_PUMP = "HEAT_PUMP"
    CHP = "CHP"
    BOILER = "BOILER"
    SOLAR_THERMAL = "SOLAR_THERMAL"

class BuildingType(str, Enum):
    RESIDENTIAL = "RESIDENTIAL"
    OFFICE = "OFFICE"
    SCHOOL = "SCHOOL"
    RETAIL = "RETAIL"
    HOTEL = "HOTEL"
    WAREHOUSE = "WAREHOUSE"
    PRODUCTION = "PRODUCTION"
    MIXED = "MIXED"

class DemandType(str, Enum):
    SPACE_HEATING = "SPACE_HEATING"
    DHW = "DHW"                     # Domestic Hot Water
    SPACE_COOLING = "SPACE_COOLING"
    ELECTRICITY = "ELECTRICITY"
    E_MOBILITY = "E_MOBILITY"

class MarketServiceType(str, Enum):
    DAY_AHEAD = "DAY_AHEAD"
    INTRADAY = "INTRADAY"
    BALANCING = "BALANCING"
    FREQUENCY = "FREQUENCY"
    CONGESTION = "CONGESTION"
    DEMAND_MANAGEMENT = "DEMAND_MANAGEMENT"

class ScenarioStrategy(str, Enum):
    SELF_CONSUMPTION = "SELF_CONSUMPTION"
    MARKET_MAXIMIZER = "MARKET_MAXIMIZER"
    BALANCED = "BALANCED"
```

## Models

### User
| Column | Type | Constraints |
|--------|------|-------------|
| id | Integer | PK, auto-increment |
| email | String(255) | Unique, not null |
| password_hash | String(255) | Not null |
| name | String(255) | Not null |
| role | Enum(Role) | Default PROSUMER |
| country | Enum(Country) | Default NL |
| created_at | DateTime | Server default now() |
| updated_at | DateTime | Server default now(), onupdate |

### Project
| Column | Type | Constraints |
|--------|------|-------------|
| id | Integer | PK |
| name | String(255) | Not null |
| description | Text | Nullable |
| project_type | Enum(ProjectType) | Default DISTRICT |
| country | Enum(Country) | Not null |
| latitude | Float | Nullable (map center) |
| longitude | Float | Nullable (map center) |
| weather_data | JSON | Nullable (imported or from city DB) |
| metadata | JSON | Nullable (project settings) |
| user_id | Integer | FK → users.id, ondelete CASCADE |
| created_at / updated_at | DateTime | Timestamps |

### Building (nPro-inspired)
| Column | Type | Constraints |
|--------|------|-------------|
| id | Integer | PK |
| name | String(255) | Not null |
| building_type | Enum(BuildingType) | Not null |
| floor_area_m2 | Float | Not null |
| num_floors | Integer | Default 1 |
| construction_year | Integer | Nullable |
| height_m | Float | Nullable |
| latitude | Float | For map placement |
| longitude | Float | For map placement |
| is_energy_hub | Boolean | Default false |
| connected_to_network | Boolean | Default false |
| heating_demand_kwh_m2_yr | Float | Nullable |
| cooling_demand_kwh_m2_yr | Float | Nullable |
| electricity_demand_kwh_m2_yr | Float | Nullable |
| metadata | JSON | Extra parameters |
| project_id | Integer | FK → projects.id, ondelete CASCADE |

### Asset
| Column | Type | Constraints |
|--------|------|-------------|
| id | Integer | PK |
| name | String(255) | Not null |
| asset_type | Enum(AssetType) | Not null |
| capacity_kw | Float | Not null, > 0 |
| storage_kwh | Float | Nullable (batteries) |
| efficiency | Float | Nullable (COP, round-trip) |
| metadata | JSON | Type-specific parameters |
| project_id | Integer | FK → projects.id, ondelete CASCADE |
| building_id | Integer | FK → buildings.id, nullable |

### DemandProfile
| Column | Type | Constraints |
|--------|------|-------------|
| id | Integer | PK |
| demand_type | Enum(DemandType) | Not null |
| resolution | String(10) | "hourly" or "monthly" |
| values | JSON | Array of floats (8760 or 24 or 12) |
| peak_kw | Float | Maximum demand |
| annual_kwh | Float | Total annual energy |
| building_id | Integer | FK → buildings.id, ondelete CASCADE |

### FlexibilityEstimate
| Column | Type | Constraints |
|--------|------|-------------|
| id | Integer | PK |
| hour | Integer | 0–23 |
| flex_up_kw | Float | Increase injection / decrease consumption |
| flex_down_kw | Float | Decrease injection / increase consumption |
| breakdown | JSON | Per-asset flex: {solar, battery, ev, hp, chp} |
| confidence | Float | 0.0–1.0 |
| date | Date | Calculation date |
| project_id | Integer | FK → projects.id, ondelete CASCADE |

### MarketService (seed/reference)
| Column | Type | Constraints |
|--------|------|-------------|
| id | Integer | PK |
| name | String(255) | Not null |
| service_type | Enum(MarketServiceType) | Not null |
| country | Enum(Country) | Not null |
| min_capacity_mw | Float | Minimum participation |
| min_duration_hours | Float | Nullable |
| price_range_eur | JSON | {min, max, avg} |
| risk_level | String(10) | LOW, MEDIUM, HIGH |
| description | Text | |

### Scenario
| Column | Type | Constraints |
|--------|------|-------------|
| id | Integer | PK |
| name | String(255) | Not null |
| strategy | Enum(ScenarioStrategy) | Not null |
| parameters | JSON | Strategy-specific config |
| results | JSON | Computed KPIs |
| project_id | Integer | FK → projects.id, ondelete CASCADE |

### Revenue
| Column | Type | Constraints |
|--------|------|-------------|
| id | Integer | PK |
| period | String(7) | "YYYY-MM" |
| amount_eur | Float | Revenue for period |
| energy_kwh | Float | Energy traded |
| project_id | Integer | FK → projects.id |
| scenario_id | Integer | FK → scenarios.id, nullable |
| market_service_id | Integer | FK → market_services.id, nullable |

### DemoSite (seed/reference)
| Column | Type | Constraints |
|--------|------|-------------|
| id | Integer | PK |
| name | String(255) | |
| country | Enum(Country) | |
| city | String(255) | |
| latitude / longitude | Float | |
| site_type | String(50) | Office, Factory, Campus, Living Lab |
| description | Text | |
| assets | JSON | Array of {type, capacity, count} |
| kpis | JSON | Target KPIs |

## Indexes

- `users`: unique on email
- `projects`: index on user_id
- `buildings`: index on project_id; index on (latitude, longitude)
- `assets`: index on project_id; index on building_id
- `demand_profiles`: index on building_id
- `flexibility_estimates`: composite index on (project_id, date)
- `revenue`: composite index on (project_id, period)
