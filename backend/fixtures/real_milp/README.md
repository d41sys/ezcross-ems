# Real MILP Fixture — CSV Files

This directory holds real measured hourly profiles for TROEF building F (2021).
The CSVs are **not committed to git** (see `.gitignore`); place them here manually.

## Expected Files

| File | Columns | Rows | Unit |
|------|---------|------|------|
| `demand_kw.csv` | `timestamp`, `demand_kw` | 8760 | kW (hourly avg) |
| `pv_kw.csv` | `timestamp`, `pv_kw` | 8760 | kW (hourly avg, PV factor already applied) |

## Format

```
timestamp,demand_kw
2021-01-01 00:00:00,7.52
2021-01-01 01:00:00,7.90
...
```

- Comma-delimited
- ISO-8601 timestamp in the first column (`YYYY-MM-DD HH:MM:SS`)
- Exactly **8760 rows** of data (one non-leap year)
- Values in **kW** (resample 15-min kWh intervals via `resample('1h').sum()`)

## Source

From the TROEF comparison notebook (not part of this repo):

- **Building**: TROEF Building 3 (`F`), single office building
- **Year**: 2021
- **PV factor**: 3.0 (applied before writing `pv_kw.csv`)
- **Simulation**: sim-90 `f 2021 p3 bat200` — 200 kWh / 100 kW battery

## How to Recover the CSVs


The CSVs come from that notebook, which needs access to the TROEF server.

## Seed Command

```bash
cd backend
unset DATABASE_URL
python -m app.seed_real_milp_fixture
```

The command is idempotent: safe to run multiple times, no duplicates created.
If the CSVs are absent it exits with a helpful message and makes no DB changes.
