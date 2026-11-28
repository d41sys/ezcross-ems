# DigiRES API Reference: Explainable AI Endpoints

**Version**: 1.0.0  
**Base URL**: `https://api.digires.eu/api/v1`  
**Authentication**: Bearer JWT token

---

## Table of Contents

1. [SHAP Explanations API](#shap-explanations-api)
2. [Counterfactual Analysis API](#counterfactual-analysis-api)
3. [Algorithm Comparison API](#algorithm-comparison-api)
4. [Algorithm Ranking API](#algorithm-ranking-api)
5. [Pareto Frontier API](#pareto-frontier-api)
6. [Confidence Intervals API](#confidence-intervals-api)
7. [Compliance Reports API](#compliance-reports-api)
8. [Error Codes](#error-codes)

---

## SHAP Explanations API

### Get SHAP Explanation for Simulation

**Endpoint**: `GET /simulations/{simulation_id}/explanations`

**Description**: Retrieve SHAP feature importance for a completed simulation.

**Path Parameters**:
- `simulation_id` (integer): ID of completed simulation

**Query Parameters**:
- `hour` (integer, optional): Specific hour (0-23 for daily, 0-8759 for annual)
- `aggregation` (string, optional): `hourly` | `daily` | `weekly`. Default: `hourly`

**Response** (200 OK):
```json
{
  "simulation_id": 123,
  "algorithm": "sac",
  "explanation_type": "shap",
  "features": [
    {
      "name": "price",
      "importance": 0.45,
      "value": 0.28,
      "unit": "EUR/kWh"
    },
    {
      "name": "battery_soc",
      "importance": 0.30,
      "value": 0.82,
      "unit": "fraction"
    },
    {
      "name": "pv_generation",
      "importance": 0.15,
      "value": 3.2,
      "unit": "kW"
    }
  ],
  "decision": "discharge",
  "decision_value": 5.2,
  "decision_unit": "kW",
  "cached": true,
  "computation_time_ms": 45
}
```

**Error Responses**:
- `404`: Simulation not found
- `403`: Unauthorized access
- `425`: SHAP computation in progress (retry after 5s)

**Example**:
```bash
curl -X GET "https://api.digires.eu/api/v1/simulations/123/explanations?hour=18" \
  -H "Authorization: Bearer YOUR_JWT_TOKEN"
```

---

## Counterfactual Analysis API

### Generate Counterfactual Scenario

**Endpoint**: `POST /simulations/{simulation_id}/counterfactuals`

**Description**: Generate "what-if" scenario by modifying parameters.

**Path Parameters**:
- `simulation_id` (integer): Base simulation ID

**Request Body**:
```json
{
  "variants": [
    {
      "parameter": "battery_capacity",
      "value": 20.0,
      "unit": "kWh"
    },
    {
      "parameter": "pv_capacity",
      "value": 10.0,
      "unit": "kWp"
    }
  ],
  "recompute": true
}
```

**Supported Parameters**:
- `battery_capacity` (5-30 kWh)
- `pv_capacity` (0-20 kWp)
- `ev_charging_shift` (0-6 hours)
- `price_threshold` (0.10-0.50 EUR/kWh)

**Response** (200 OK):
```json
{
  "counterfactual_id": 456,
  "baseline_simulation_id": 123,
  "variants_applied": [
    {
      "parameter": "battery_capacity",
      "original_value": 15.0,
      "new_value": 20.0,
      "unit": "kWh"
    }
  ],
  "results": {
    "cost_delta": -3.50,
    "cost_delta_pct": -12.0,
    "import_delta_kwh": -2.3,
    "export_delta_kwh": 1.1,
    "self_consumption_delta_pct": 15.0
  },
  "constraint_violations": [],
  "computation_time_ms": 8450
}
```

**Error Responses**:
- `400`: Invalid parameter or constraint violation
- `404`: Base simulation not found
- `422`: Counterfactual generation failed

**Example**:
```bash
curl -X POST "https://api.digires.eu/api/v1/simulations/123/counterfactuals" \
  -H "Authorization: Bearer YOUR_JWT_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "variants": [
      {"parameter": "battery_capacity", "value": 20.0, "unit": "kWh"}
    ],
    "recompute": true
  }'
```

---

## Algorithm Comparison API

### Compare Multiple Algorithms

**Endpoint**: `POST /simulations/{simulation_id}/compare`

**Description**: Run multiple algorithms on same problem for comparison.

**Path Parameters**:
- `simulation_id` (integer): Reference simulation for problem inputs

**Request Body**:
```json
{
  "algorithms": ["rule_based", "milp", "sac", "ppo", "hybrid_milp"],
  "timeout_seconds": 300,
  "parallel": true
}
```

**Response** (200 OK):
```json
{
  "comparison_id": "cmp_789",
  "problem_summary": {
    "buildings": 1,
    "assets": 5,
    "horizon_hours": 24
  },
  "results": [
    {
      "algorithm": "milp",
      "status": "completed",
      "cost": 12.45,
      "runtime_seconds": 8.2,
      "violations": 0,
      "explainable": true
    },
    {
      "algorithm": "sac",
      "status": "completed",
      "cost": 12.51,
      "runtime_seconds": 0.008,
      "violations": 0,
      "explainable": true
    }
  ],
  "ranking": [
    {"rank": 1, "algorithm": "milp", "score": 0.95},
    {"rank": 2, "algorithm": "sac", "score": 0.93}
  ]
}
```

---

## Algorithm Ranking API

### Rank Algorithms by Criteria

**Endpoint**: `POST /algorithm-ranking`

**Description**: Multi-criteria weighted ranking of algorithm results.

**Request Body**:
```json
{
  "results": [
    {
      "algorithm": "milp",
      "cost": 12.45,
      "runtime_seconds": 8.2,
      "violations": 0,
      "explainability_score": 0.8
    },
    {
      "algorithm": "sac",
      "cost": 12.51,
      "runtime_seconds": 0.008,
      "violations": 0,
      "explainability_score": 0.95
    }
  ],
  "criteria": {
    "cost_weight": 0.4,
    "speed_weight": 0.3,
    "reliability_weight": 0.2,
    "explainability_weight": 0.1
  }
}
```

**Response** (200 OK):
```json
{
  "ranked_results": [
    {
      "rank": 1,
      "algorithm": "sac",
      "total_score": 0.93,
      "score_breakdown": {
        "cost_score": 0.90,
        "speed_score": 1.0,
        "reliability_score": 1.0,
        "explainability_score": 0.95
      }
    }
  ]
}
```

### Get Ranking Presets

**Endpoint**: `GET /algorithm-ranking/presets`

**Response** (200 OK):
```json
{
  "presets": [
    {
      "name": "balanced",
      "cost_weight": 0.3,
      "speed_weight": 0.3,
      "reliability_weight": 0.2,
      "explainability_weight": 0.2
    },
    {
      "name": "cost_optimized",
      "cost_weight": 0.7,
      "speed_weight": 0.1,
      "reliability_weight": 0.1,
      "explainability_weight": 0.1
    }
  ]
}
```

---

## Pareto Frontier API

### Compute Pareto Frontier

**Endpoint**: `POST /pareto-frontier`

**Description**: Identify non-dominated solutions for multi-objective optimization.

**Request Body**:
```json
{
  "results": [
    {
      "algorithm": "milp",
      "cost": 12.45,
      "runtime_seconds": 8.2,
      "emissions_kg": 3.1
    },
    {
      "algorithm": "sac",
      "cost": 12.51,
      "runtime_seconds": 0.008,
      "emissions_kg": 3.2
    }
  ],
  "objectives": [
    {"name": "cost", "direction": "minimize"},
    {"name": "runtime_seconds", "direction": "minimize"}
  ]
}
```

**Response** (200 OK):
```json
{
  "pareto_optimal": [
    {"algorithm": "milp", "dominated": false},
    {"algorithm": "sac", "dominated": false}
  ],
  "dominated": [
    {"algorithm": "rule_based", "dominated_by": ["milp", "sac"]}
  ],
  "recommendations": {
    "best_cost": "milp",
    "best_speed": "sac",
    "most_balanced": "sac"
  },
  "pareto_ratio": 0.67
}
```

---

## Confidence Intervals API

### Compute Confidence Intervals

**Endpoint**: `POST /confidence-intervals`

**Description**: Run stochastic algorithm multiple times to quantify uncertainty.

**Request Body**:
```json
{
  "inputs": {
    "building_id": 1,
    "assets": [/* asset configs */],
    "price_forecast": [/* hourly prices */]
  },
  "algorithm_name": "sac",
  "n_runs": 5,
  "seeds": [42, 43, 44, 45, 46],
  "confidence_level": 0.95
}
```

**Response** (200 OK):
```json
{
  "algorithm": "sac",
  "n_runs": 5,
  "kpi_statistics": {
    "cost": {
      "mean": 12.51,
      "std": 0.12,
      "ci_lower": 12.39,
      "ci_upper": 12.63,
      "confidence_level": 0.95
    }
  },
  "hourly_dispatch_ci": [
    {
      "hour": 0,
      "mean": 2.3,
      "std": 0.15,
      "ci_lower": 2.15,
      "ci_upper": 2.45
    }
  ]
}
```

---

## Compliance Reports API

### Generate Compliance Report

**Endpoint**: `POST /compliance/report`

**Description**: Generate EU AI Act compliance report for audit.

**Request Body**:
```json
{
  "start_date": "2026-06-01",
  "end_date": "2026-06-30",
  "environment_ids": [1, 2, 3],
  "format": "pdf"
}
```

**Response** (200 OK):
```json
{
  "report_id": "rpt_abc123",
  "generated_at": "2026-07-22T14:30:00Z",
  "period": {
    "start": "2026-06-01",
    "end": "2026-06-30"
  },
  "summary": {
    "total_simulations": 450,
    "algorithm_usage": {
      "sac": 245,
      "milp": 128,
      "rule_based": 45,
      "hybrid_milp": 32
    },
    "explainability_coverage": 1.0,
    "human_override_rate": 0.051
  },
  "download_url": "https://api.digires.eu/reports/rpt_abc123.pdf",
  "expires_at": "2026-07-29T14:30:00Z"
}
```

---

## Error Codes

| Code | Description | Resolution |
|------|-------------|------------|
| 400 | Bad Request | Check request body schema |
| 401 | Unauthorized | Provide valid JWT token |
| 403 | Forbidden | Insufficient permissions |
| 404 | Not Found | Verify resource ID exists |
| 422 | Unprocessable Entity | Fix validation errors |
| 425 | Too Early | Wait for background computation |
| 429 | Rate Limit Exceeded | Slow down requests |
| 500 | Internal Server Error | Contact support |

**Standard Error Response**:
```json
{
  "error": {
    "code": "INVALID_PARAMETER",
    "message": "Battery capacity must be between 5 and 30 kWh",
    "details": {
      "parameter": "battery_capacity",
      "value": 50.0,
      "allowed_range": [5.0, 30.0]
    }
  }
}
```

---

## Rate Limits

| Endpoint | Limit | Window |
|----------|-------|--------|
| GET /explanations | 100 | 1 minute |
| POST /counterfactuals | 20 | 1 minute |
| POST /compare | 10 | 5 minutes |
| POST /pareto-frontier | 50 | 1 minute |
| POST /confidence-intervals | 5 | 10 minutes |

**Rate Limit Headers**:
```
X-RateLimit-Limit: 100
X-RateLimit-Remaining: 87
X-RateLimit-Reset: 1722345678
```

---

**Last Updated**: 2026-07-22  
**API Version**: v1  
**OpenAPI Spec**: https://api.digires.eu/openapi.json
