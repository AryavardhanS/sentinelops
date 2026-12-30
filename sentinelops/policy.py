"""Independent evidence and action validation. The model cannot override it."""
from dataclasses import dataclass
from typing import Callable

EvidenceMap = dict[str, dict]


@dataclass(frozen=True)
class Rule:
    required: tuple[str, ...]
    predicate: Callable[[EvidenceMap], bool]
    action: str | None
    label: str


def has_log(e, text):
    return any(text.lower() in entry.lower() for entry in e["logs"]["entries"])


RULES = {
    "db_pool_exhaustion": Rule(
        ("metrics", "logs", "database"),
        lambda e: e["metrics"]["error_rate_pct"] >= 5
        and e["database"]["pool_used"] >= e["database"]["pool_size"]
        and e["database"]["idle_in_transaction"] >= 5
        and has_log(e, "connection acquisition timed out"),
        "reset_db_pool", "Database connection pool exhausted by idle transactions",
    ),
    "memory_pressure": Rule(
        ("metrics", "logs"),
        lambda e: e["metrics"]["error_rate_pct"] >= 5
        and e["metrics"]["memory_pct"] >= 90 and has_log(e, "OutOfMemory"),
        "restart_payment_worker", "Payment worker under memory pressure",
    ),
    "deployment_regression": Rule(
        ("metrics", "logs", "deployment"),
        lambda e: e["metrics"]["error_rate_pct"] >= 5
        and e["deployment"]["minutes_since_deploy"] <= 30
        and e["deployment"]["error_after_pct"] - e["deployment"]["error_before_pct"] >= 5
        and bool(e["deployment"]["config_diff"])
        and has_log(e, "ConfigValidationError"),
        "rollback_deployment", "Recent configuration introduced a payment failure",
    ),
    "dependency_outage": Rule(
        ("metrics", "logs", "dependencies"),
        lambda e: e["metrics"]["error_rate_pct"] >= 5
        and not e["dependencies"]["ledger"]["healthy"] and has_log(e, "ledger upstream HTTP 503"),
        "restore_ledger", "Unhealthy ledger dependency",
    ),
    "slow_database_queries": Rule(
        ("metrics", "logs", "database"),
        lambda e: e["metrics"]["error_rate_pct"] >= 5
        and e["database"]["p95_query_ms"] >= 1000
        and e["database"].get("index_present") is False
        and has_log(e, "query timeout"),
        "restore_query_index", "Slow database queries caused by a missing index",
    ),
    "healthy": Rule(
        ("metrics", "logs", "dependencies"),
        lambda e: e["metrics"]["error_rate_pct"] < 1 and e["metrics"]["p95_ms"] < 250
        and e["dependencies"]["ledger"]["healthy"] and e["dependencies"]["database"]["healthy"]
        and not any("ERROR" in s for s in e["logs"]["entries"]),
        None, "No supported active incident",
    ),
}


def supported(rule: Rule, evidence: EvidenceMap) -> bool:
    if not set(rule.required) <= evidence.keys():
        return False
    try:
        return bool(rule.predicate(evidence))
    except (KeyError, TypeError, ValueError):
        return False


def matches(evidence: EvidenceMap) -> list[str]:
    return [key for key, rule in RULES.items() if supported(rule, evidence)]


def validate_conclusion(diagnosis: str, citations: list[str],
                        evidence: list[dict]) -> tuple[bool, str]:
    found = {item["tool"]: item["data"] for item in evidence if item["ok"]}
    known_ids = {item["id"] for item in evidence if item["ok"]}
    if not set(citations) <= known_ids:
        return False, "Unknown or failed evidence citation."
    if diagnosis == "unknown":
        return True, "Escalation: no approved diagnosis."
    if diagnosis not in RULES:
        return False, "Diagnosis is not in the policy catalog."
    rule = RULES[diagnosis]
    required_ids = {
        item["id"] for item in evidence if item["ok"] and item["tool"] in rule.required
    }
    if not supported(rule, found) or not required_ids <= set(citations):
        return False, "Required corroborating evidence or citations are missing."
    if any(key != diagnosis for key in matches(found)):
        return False, "Conflicting diagnoses: require human investigation."
    return True, "Required evidence verified."
