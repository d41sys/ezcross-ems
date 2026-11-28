"""Phase 3A tests — District pure step physics + EzcrossMultiAgentEnv.

These verify the multi-agent environment foundation that MARL algorithms
(QMIX) build on. They are deterministic and dependency-free (no torch).

    pytest tests/test_qmix_env.py -v
"""

from __future__ import annotations

from ezcross_engine.building import Building
from ezcross_engine.data import EnergyProfile
from ezcross_engine.devices import Battery
from ezcross_engine.district import District
from ezcross_engine.env import ACTION_SET, EzcrossMultiAgentEnv


def _battery(capacity_kwh: float = 10.0) -> Battery:
    return Battery(
        name="bess",
        capacity_kwh=capacity_kwh,
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        charge_efficiency=1.0,  # unity → exact SoC arithmetic in assertions
        discharge_efficiency=1.0,
        soc_min=0.0,
        soc_max=1.0,
        soc_initial=0.5,
    )


def _district(transformer_limit_kw: float | None = None) -> District:
    """3 buildings: house-1 has a battery + flat 2 kW load, 2/3 are loads only."""
    horizon = 24
    flat2 = tuple(2.0 for _ in range(horizon))
    flat1 = tuple(1.0 for _ in range(horizon))
    return District(
        name="lec-env-test",
        buildings=(
            Building(
                name="house-1",
                energy_profile=EnergyProfile(values=flat2),
                battery=_battery(),
            ),
            Building(name="house-2", energy_profile=EnergyProfile(values=flat2)),
            Building(name="house-3", energy_profile=EnergyProfile(values=flat1)),
        ),
        grid_limit_kw=100.0,
        transformer_limit_kw=transformer_limit_kw,
        horizon_hours=horizon,
    )


# ── District pure physics ─────────────────────────────────────────────────────


def test_reset_returns_initial_soc_for_battery_buildings_only() -> None:
    """reset() yields SoC only for buildings with a battery (kWh, at soc_initial)."""
    district = _district()
    soc = district.reset()
    # Only house-1 has a battery; 10 kWh * 0.5 initial = 5 kWh.
    assert soc == {"house-1": 5.0}


def test_step_charge_raises_soc_and_idle_load_unchanged() -> None:
    """A +5 kW charge action on house-1 stores energy and adds to district import."""
    district = _district()
    soc = district.reset()
    # Charge house-1 at full power (+5 kW). Unity efficiency → SoC +5 kWh*dt.
    result = district.step({"house-1": 5.0}, hour=0, soc_state=soc)
    # SoC: 5 + 5kW * 1h * 1.0 = 10 kWh (capped at soc_max=1.0 → 10).
    assert result.info["soc_state"]["house-1"] == 10.0
    # District net = (2-0+5 charge) + 2 + 1 = 10 kW import, no export.
    assert result.info["import_kw"] == 10.0
    assert result.info["export_kw"] == 0.0


def test_step_discharge_lowers_soc_and_reduces_import() -> None:
    """A discharge action draws from the battery and lowers district import."""
    district = _district()
    soc = district.reset()
    result = district.step({"house-1": -5.0}, hour=0, soc_state=soc)
    # SoC: 5 - 5kW*1h/1.0 = 0 kWh.
    assert result.info["soc_state"]["house-1"] == 0.0
    # District net = (2 - 5 discharge) + 2 + 1 = 0 kW.
    assert result.info["import_kw"] == 0.0


def test_step_is_pure_does_not_mutate_input_soc() -> None:
    """step() must not mutate the caller's soc_state dict (immutability rule)."""
    district = _district()
    soc = district.reset()
    snapshot = dict(soc)
    district.step({"house-1": 5.0}, hour=0, soc_state=soc)
    assert soc == snapshot


def test_terminated_flag_set_on_last_hour() -> None:
    district = _district()
    soc = district.reset()
    mid = district.step({}, hour=5, soc_state=soc)
    assert mid.terminated is False
    last = district.step({}, hour=23, soc_state=soc)
    assert last.terminated is True


def test_transformer_excess_reported_when_over_limit() -> None:
    """transformer_excess_kw is positive when district import exceeds the limit."""
    district = _district(transformer_limit_kw=3.0)
    soc = district.reset()
    # Idle: net = 2 + 2 + 1 = 5 kW import > 3 kW limit → excess 2 kW.
    result = district.step({}, hour=0, soc_state=soc)
    assert result.info["transformer_excess_kw"] == 2.0


# ── EzcrossMultiAgentEnv ───────────────────────────────────────────────────────


def test_env_descriptors_match_district() -> None:
    env = EzcrossMultiAgentEnv(_district())
    assert env.n_agents == 3
    assert env.n_actions == len(ACTION_SET)
    assert env.horizon_hours == 24
    # global state = 3 agents * 3 + 2 = 11
    assert env.global_state_size == 11
    assert len(env.global_state) == 11


def test_env_reset_returns_obs_for_every_agent() -> None:
    env = EzcrossMultiAgentEnv(_district())
    obs = env.reset()
    assert set(obs.keys()) == {"house-1", "house-2", "house-3"}
    for vector in obs.values():
        assert len(vector) == env.obs_size


def test_env_full_episode_rolls_to_termination() -> None:
    """Stepping the full horizon with idle actions terminates exactly once."""
    env = EzcrossMultiAgentEnv(_district())
    env.reset()
    idle = ACTION_SET.index(0.0)
    actions = {a.name: idle for a in env.agents}
    terminated = False
    steps = 0
    while not terminated:
        out = env.step(actions)
        terminated = out.terminated
        steps += 1
        assert steps <= env.horizon_hours
    assert steps == env.horizon_hours


def test_env_step_after_termination_raises() -> None:
    env = EzcrossMultiAgentEnv(_district())
    env.reset()
    idle = {a.name: ACTION_SET.index(0.0) for a in env.agents}
    for _ in range(env.horizon_hours):
        env.step(idle)
    try:
        env.step(idle)
    except RuntimeError as exc:
        assert "terminated" in str(exc)
    else:
        raise AssertionError("expected RuntimeError after termination")


def test_env_charge_action_increases_soc_fraction_observation() -> None:
    """Charging raises house-1's SoC-fraction component of the next observation."""
    env = EzcrossMultiAgentEnv(_district())
    env.reset()
    charge_full = ACTION_SET.index(1.0)
    actions = {"house-1": charge_full}
    out = env.step(actions)
    # obs vector index 3 is soc_fraction; started at 0.5, charging raises it.
    assert out.observations["house-1"][3] > 0.5


def test_env_transformer_violation_penalizes_reward() -> None:
    """A tight transformer limit makes the shaped reward strictly worse."""
    loose = EzcrossMultiAgentEnv(_district(transformer_limit_kw=100.0))
    tight = EzcrossMultiAgentEnv(_district(transformer_limit_kw=1.0))
    loose.reset()
    tight.reset()
    idle = {a.name: ACTION_SET.index(0.0) for a in loose.agents}
    loose_reward = loose.step(idle).reward
    tight_reward = tight.step(idle).reward
    assert tight_reward < loose_reward
