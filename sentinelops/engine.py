"""Bounded agent loop, concurrent read-only tool executor, and verification."""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import uuid4

from .lab import Lab, TOOLS
from .planners import Planner
from .policy import RULES, validate_conclusion
from .scenarios import ACTIONS

ALERT = "Payment service alert: investigate current error rate and service health."


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def event(run, kind, text, **details):
    run["trace"].append({"at": now(), "kind": kind, "text": text, **details})


class Engine:
    def __init__(self, lab: Lab, planner: Planner, max_rounds: int = 6):
        self.lab, self.planner = lab, planner
        self.max_rounds = max_rounds

    def _read(self, case_id, tool):
        started = time.perf_counter()
        try:
            data = self.lab.read(case_id, tool)
            return {"tool": tool, "ok": True, "data": data,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1)}
        except Exception as exc:
            return {"tool": tool, "ok": False, "data": {"error": str(exc)},
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1)}

    def investigate(self, case_id):
        started = time.perf_counter()
        run = {
            "id": uuid4().hex, "case_id": case_id, "created_at": now(),
            "alert": ALERT, "planner": self.planner.name, "status": "investigating",
            "diagnosis": "unknown", "summary": "", "citations": [],
            "action": None, "evidence": [], "trace": [], "verification": None,
            "rounds": 0, "investigation_ms": 0,
        }
        feedback = []
        event(run, "alert", ALERT)
        for round_id in range(1, self.max_rounds + 1):
            run["rounds"] = round_id
            try:
                decision = self.planner.decide(run["evidence"], feedback, ALERT)
            except Exception as exc:
                feedback.append("Planner response failed schema validation or connection.")
                event(run, "planner_error", f"Planner response failed: {type(exc).__name__}")
                if round_id >= 2:
                    break
                continue
            event(run, "plan", decision.rationale, decision=decision.model_dump())
            if decision.kind == "investigate":
                seen = {item["tool"] for item in run["evidence"]}
                selected = [t for t in decision.tools if t in TOOLS and t not in seen]
                if not selected:
                    feedback.append("No fresh tools selected. Conclude using existing evidence.")
                    event(run, "policy", feedback[-1])
                    continue
                # Stable evidence order even if calls finish in parallel.
                with ThreadPoolExecutor(max_workers=len(selected)) as executor:
                    results = list(executor.map(lambda t: self._read(case_id, t), selected))
                for observation in results:
                    observation["id"] = f"E{len(run['evidence']) + 1}"
                    run["evidence"].append(observation)
                    event(run, "tool", f"{observation['tool']}: "
                          f"{'success' if observation['ok'] else 'failed'}",
                          evidence_id=observation["id"], latency_ms=observation["latency_ms"])
                continue
            ok, message = validate_conclusion(decision.diagnosis, decision.citations, run["evidence"])
            event(run, "policy", message)
            if not ok:
                feedback.append(message)
                continue
            run["diagnosis"] = decision.diagnosis
            run["citations"] = decision.citations
            if decision.diagnosis == "unknown":
                run["summary"] = "No verified diagnosis. Escalate to an on-call engineer."
                run["status"] = "escalated"
            else:
                rule = RULES[decision.diagnosis]
                run["summary"] = rule.label
                if rule.action:
                    run["action"] = {"id": rule.action, "description": ACTIONS[rule.action]}
                    run["status"] = "awaiting_approval"
                    event(run, "approval", "Waiting for explicit human approval.")
                else:
                    run["status"] = "healthy"
            break
        if run["status"] == "investigating":
            run["status"] = "escalated"
            run["summary"] = "Investigation budget exhausted without a validated conclusion."
            event(run, "policy", "Fail closed: no remediation proposed.")
        run["investigation_ms"] = round((time.perf_counter() - started) * 1000, 1)
        return run

    def remediate_and_verify(self, run):
        """Only called after the storage layer atomically claims human approval."""
        if run["status"] != "applying" or not run.get("action"):
            raise ValueError("Run has not been approved for remediation.")
        expected = RULES.get(run["diagnosis"])
        ok, _ = validate_conclusion(run["diagnosis"], run["citations"], run["evidence"])
        if not ok or expected is None or expected.action != run["action"]["id"]:
            run["status"] = "failed"
            event(run, "policy", "Approval-time policy revalidation failed; no action taken.")
            return run
        event(run, "remediation", "Executing allowlisted action in simulator.")
        try:
            outcome = self.lab.apply(run["case_id"], expected.action)
            if not outcome.get("applied"):
                run["status"] = "failed"
                event(run, "remediation", "Sandbox refused action.")
                return run
            probes = [self.lab.probe(run["case_id"]) for _ in range(3)]
            metrics = self.lab.read(run["case_id"], "metrics")
            recovered = all(p["http_status"] == 200 for p in probes) and (
                metrics["error_rate_pct"] < 1 and metrics["p95_ms"] < 250
            )
            run["verification"] = {"applied": outcome, "probes": probes,
                                   "metrics": metrics, "passed": recovered}
            run["status"] = "resolved" if recovered else "failed"
            event(run, "verification", "All recovery checks passed." if recovered
                  else "Recovery checks failed; escalate.")
        except Exception as exc:
            run["status"] = "failed"
            event(run, "verification", f"Remediation or verification failed: {type(exc).__name__}")
        return run
