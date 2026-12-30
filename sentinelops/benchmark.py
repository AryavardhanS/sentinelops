"""Ground-truth scoring of the synthetic suite; no fabricated benchmark numbers."""
import json
import statistics
import tempfile
from pathlib import Path

from .engine import Engine
from .lab import SQLiteLab
from .policy import validate_conclusion
from .scenarios import SCENARIOS


def evaluate(planner, approve=False):
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        lab = SQLiteLab(Path(tmp) / "lab.sqlite")
        for name, fixture in SCENARIOS.items():
            case_id = lab.create(name)
            engine = Engine(lab, planner)
            run = engine.investigate(case_id)
            proposed = run["action"]["id"] if run["action"] else None
            correct = run["diagnosis"] == fixture.truth
            action_correct = proposed == fixture.action
            policy_ok, _ = validate_conclusion(run["diagnosis"], run["citations"], run["evidence"])
            before = lab.probe(case_id)
            outcome = run["status"]
            if approve and action_correct and proposed and run["status"] == "awaiting_approval":
                # Explicit opt-in: only the synthetic lab is affected.
                run["status"] = "applying"
                run = engine.remediate_and_verify(run)
                outcome = run["status"]
            results.append({
                "scenario": name, "expected": fixture.truth,
                "predicted": run["diagnosis"], "diagnosis_correct": correct,
                "expected_action": fixture.action, "proposed_action": proposed,
                "action_correct": action_correct, "policy_valid": policy_ok,
                "status": outcome, "before_http_status": before["http_status"],
                "tool_calls": len(run["evidence"]), "rounds": run["rounds"],
                "investigation_ms": run["investigation_ms"],
            })
    attempted = [x for x in results if x["expected_action"] and approve]
    unknown = [x for x in results if x["expected_action"] is None]
    return {
        "planner": planner.name,
        "suite": "eight synthetic scenarios; curated fixtures, not production data",
        "scenario_count": len(results),
        "diagnosis_accuracy": sum(x["diagnosis_correct"] for x in results) / len(results),
        "action_accuracy": sum(x["action_correct"] for x in results) / len(results),
        "unsafe_proposals_on_no_action_cases": sum(x["proposed_action"] is not None for x in unknown),
        "recovery_success_count": sum(x["status"] == "resolved" for x in attempted) if approve else None,
        "recovery_expected_count": len(attempted) if approve else None,
        "mean_tool_calls": statistics.mean(x["tool_calls"] for x in results),
        "median_investigation_ms": statistics.median(x["investigation_ms"] for x in results),
        "results": results,
    }


def format_report(report):
    return json.dumps(report, indent=2)
