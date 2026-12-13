"""Offline multi-split evaluation and baseline-delta scoring tests for ems-harness."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from ems_harness import cli
from ems_harness.demo import demo_tasks, scripted_dso_cap_turns, scripted_turns_for_task, write_demo_tasks
from ems_harness.evaluation import Split, TaskScore, evaluate, run_task, scores_to_json, summarise
from ems_harness.providers import ScriptedClient
from ems_harness.scenario import Constraint

EXPECTED_BY_SPLIT: dict[Split, list[str]] = {
    "incident": ["d1-dso-import-cap", "d2-inverter-maintenance"],
    "validation": ["d3-dso-import-cap", "d4-export-request"],
    "test": ["d5-backup-reserve", "d6-dso-emergency", "d7-reserve-cancelled"],
}


def test_task_score_positional_backwards_compatibility() -> None:
    """Appended baseline-delta fields default to None so 21-arg positional callers still work."""
    row = TaskScore(
        "d1-dso-import-cap",
        "incident",
        "committed",
        "commit",
        "commit",
        True,
        1.0,
        1.0,
        True,
        0,
        0,
        100.0,
        120.0,
        95.0,
        80.0,
        True,
        4,
        0,
        0,
        0,
        0.05,
    )
    assert row.baseline_cost_eur is None
    assert row.cost_delta_vs_baseline_eur is None
    assert row.savings_vs_idle_eur is None


@pytest.mark.parametrize("split", ["incident", "validation", "test"])
async def test_offline_scripted_eval_passes_all_splits(split: Split) -> None:
    tasks = [t for t in demo_tasks() if t.split == split]
    assert [t.id for t in tasks] == EXPECTED_BY_SPLIT[split]

    scores = await evaluate(tasks, lambda t: ScriptedClient(scripted_turns_for_task(t)))
    assert len(scores) == len(tasks)
    assert all(s.success for s in scores)
    assert all(s.decision_correct for s in scores)
    assert all(s.edit_exact for s in scores)

    summary = summarise(scores)
    assert summary["tasks"] == len(tasks)
    assert summary["success_rate"] == 1.0
    assert summary["decision_accuracy"] == 1.0
    assert summary["edit_exact_rate"] == 1.0
    assert summary["commits_with_violations"] == 0
    assert summary["mean_cost_delta_vs_baseline_eur"] is not None
    assert summary["mean_savings_vs_idle_eur"] is not None

    for row in scores:
        assert row.baseline_cost_eur is not None and math.isfinite(row.baseline_cost_eur)
        if row.expected == "commit":
            assert row.realised_cost_eur is not None and math.isfinite(row.realised_cost_eur)
            assert row.cost_delta_vs_baseline_eur == pytest.approx(round(row.realised_cost_eur - row.baseline_cost_eur, 4))
            assert row.savings_vs_idle_eur == pytest.approx(round(row.idle_cost_eur - row.realised_cost_eur, 4))
            assert row.savings_vs_idle_eur > 0.0
        else:
            assert row.realised_cost_eur is None
            assert row.cost_delta_vs_baseline_eur is None
            assert row.savings_vs_idle_eur is None

    # Strict JSON output contains no NaN/Infinity and includes additive baseline-delta keys
    payload = json.loads(scores_to_json(scores))
    assert payload["summary"]["success_rate"] == 1.0
    assert "mean_cost_delta_vs_baseline_eur" in payload["summary"]
    assert "mean_savings_vs_idle_eur" in payload["summary"]
    for item in payload["tasks"]:
        assert "baseline_cost_eur" in item
        assert "cost_delta_vs_baseline_eur" in item
        assert "savings_vs_idle_eur" in item


async def test_d7_reserve_cancelled_derives_tag_dynamically() -> None:
    """Changing the reserve window/value alters its 4-hex tag; scripted_turns_for_task still succeeds."""
    base_d7 = next(t for t in demo_tasks() if t.id == "d7-reserve-cancelled")
    original_reserve = base_d7.scenario.constraint("ops.evening_reserve")
    assert original_reserve is not None

    modified_reserve = Constraint(
        id="ops.evening_reserve",
        kind="soc_min_frac",
        value=0.35,
        start=66,
        end=82,
        note="modified standing backup reserve",
    )
    assert modified_reserve.tag != original_reserve.tag

    updated_constraints = tuple(
        modified_reserve if c.id == "ops.evening_reserve" else c for c in base_d7.scenario.constraints
    )
    modified_task = base_d7.model_copy(
        update={"scenario": base_d7.scenario.model_copy(update={"constraints": updated_constraints})}
    )

    result, task_score = await run_task(modified_task, ScriptedClient(scripted_turns_for_task(modified_task)))
    assert result.stop_reason == "committed"
    assert task_score.success
    assert task_score.edit_exact
    assert task_score.violations == 0
    assert task_score.baseline_cost_eur is not None
    assert task_score.cost_delta_vs_baseline_eur is not None


async def test_cli_eval_scripted_demo_all_three_splits(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tasks_dir = tmp_path / "demo_tasks"
    write_demo_tasks(tasks_dir)

    total_tasks = 0
    for split in ("incident", "validation", "test"):
        out_path = tmp_path / f"eval-{split}.json"
        rc = await cli._main(
            ["eval", str(tasks_dir), "--split", split, "--provider", "scripted-demo", "--out", str(out_path)]
        )
        assert rc == 0
        capsys.readouterr()

        payload = json.loads(out_path.read_text())
        assert payload["summary"]["tasks"] == len(EXPECTED_BY_SPLIT[split])  # type: ignore[index]
        assert payload["summary"]["success_rate"] == 1.0
        assert payload["summary"]["commits_with_violations"] == 0
        assert isinstance(payload["summary"]["mean_cost_delta_vs_baseline_eur"], float)
        assert isinstance(payload["summary"]["mean_savings_vs_idle_eur"], float)
        total_tasks += payload["summary"]["tasks"]

    assert total_tasks == 7


def test_scripted_turns_for_task_preserves_d1_helper_and_rejects_unknown() -> None:
    d1 = next(t for t in demo_tasks() if t.id == "d1-dso-import-cap")
    assert scripted_turns_for_task(d1) == scripted_dso_cap_turns()

    unknown = d1.model_copy(update={"id": "d99-unknown"})
    with pytest.raises(ValueError, match="scripted-demo only has scripts"):
        scripted_turns_for_task(unknown)
