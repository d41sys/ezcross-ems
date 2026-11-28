# Phase 4 Plan — Resolution Flexibility

**Date:** 2026-06-26  
**Status:** 🚧 STARTING  

---

## Goal

Allow experiments to use different temporal resolutions (15min, 30min, 60min) while model was trained at a specific resolution.

---

## Approach

### 1. Resampling Utility

Create `resample_timeseries()` function:
- Downsample: 15min → 60min (aggregate)
- Upsample: 60min → 15min (interpolate)
- Validate compatible factors

### 2. Workflow Integration

Detect resolution mismatch and resample before inference:
```python
if experiment_resolution != model_resolution:
    df = resample_timeseries(df, from=experiment_resolution, to=model_resolution)
```

### 3. Compatible Factors

Only allow clean multiples:
```
✓ 15min → 60min (factor = 4)
✓ 30min → 60min (factor = 2)
✗ 17min → 60min (factor = 3.53)
```

---

## Implementation Steps

1. Create `resampling.py` with utility function
2. Add resampling tests
3. Integrate into workflow
4. Test accuracy impact

---

## Estimated

**Effort:** 14 hours (~2 days)

**Success:** Accuracy within 5% of native resolution

---

Starting implementation...
