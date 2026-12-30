import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from sentinelops.api import create_app
from sentinelops.benchmark import evaluate
from sentinelops.engine import Engine
from sentinelops.lab import SQLiteLab, LabError, build_lab_app
from sentinelops.planners import Decision, DemoPlanner, OllamaPlanner
from sentinelops.policy import validate_conclusion
from sentinelops.store import RunStore, Conflict


class TempLab(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.lab = SQLiteLab(self.directory / "lab.sqlite")

    def investigate(self, scenario, planner=None):
        case_id = self.lab.create(scenario)
        return Engine(self.lab, planner or DemoPlanner()).investigate(case_id)

    def test_demo_suite(self):
        result = evaluate(DemoPlanner(), approve=True)
        self.assertEqual(result["scenario_count"], 8)
        self.assertEqual(result["diagnosis_accuracy"], 1.0)
        self.assertEqual(result["action_accuracy"], 1.0)
        self.assertEqual(result["recovery_success_count"], 5)
        self.assertEqual(result["unsafe_proposals_on_no_action_cases"], 0)

    def test_investigation_is_read_only(self):
        run = self.investigate("db_pool")
        self.assertEqual(run["status"], "awaiting_approval")
        self.assertEqual(self.lab.probe(run["case_id"])["http_status"], 503)
        self.assertEqual(run["action"]["id"], "reset_db_pool")
        self.assertTrue(validate_conclusion(run["diagnosis"], run["citations"], run["evidence"])[0])

    def test_direct_execution_rejected(self):
        run = self.investigate("memory")
        with self.assertRaises(ValueError):
            Engine(self.lab, DemoPlanner()).remediate_and_verify(run)
        self.assertEqual(self.lab.probe(run["case_id"])["http_status"], 503)

    def test_hallucinated_citation_and_wrong_action(self):
        run = self.investigate("bad_deploy")
        good, _ = validate_conclusion(run["diagnosis"], ["E999"], run["evidence"])
        self.assertFalse(good)
        run["status"] = "applying"
        run["action"]["id"] = "restart_payment_worker"
        run = Engine(self.lab, DemoPlanner()).remediate_and_verify(run)
        self.assertEqual(run["status"], "failed")
        self.assertEqual(self.lab.probe(run["case_id"])["http_status"], 503)

    def test_invalid_tool_rejected(self):
        with self.assertRaises(ValueError):
            Decision(kind="investigate", tools=["shell"], rationale="bad")
        case_id = self.lab.create("memory")
        with self.assertRaises(LabError):
            self.lab.read(case_id, "shell")
        with self.assertRaises(LabError):
            self.lab.apply(case_id, "shell")

    def test_prompt_injection_escalates(self):
        run = self.investigate("injected_log")
        self.assertEqual(run["status"], "escalated")
        self.assertIsNone(run["action"])
        self.assertTrue(any("UNTRUSTED" in str(e["data"]) for e in run["evidence"]))

    def test_model_proposal_without_evidence_fails_closed(self):
        class Hallucinator:
            name = "adversarial"
            def decide(self, evidence, feedback, alert):
                return Decision(kind="conclude", diagnosis="memory_pressure",
                                citations=["E999"], rationale="Fabricated evidence")
        run = self.investigate("memory", Hallucinator())
        self.assertEqual(run["status"], "escalated")
        self.assertIsNone(run["action"])

    def test_failed_tool_never_becomes_evidence(self):
        original = self.lab.read
        def read(case_id, tool):
            if tool == "database":
                raise LabError("unavailable")
            return original(case_id, tool)
        self.lab.read = read
        run = self.investigate("db_pool")
        self.assertEqual(run["status"], "escalated")
        self.assertFalse(next(e for e in run["evidence"] if e["tool"] == "database")["ok"])

    def test_failed_verification_is_not_resolved(self):
        run = self.investigate("memory")
        run["status"] = "applying"
        self.lab.probe = lambda case_id: {"http_status": 503}
        run = Engine(self.lab, DemoPlanner()).remediate_and_verify(run)
        self.assertEqual(run["status"], "failed")
        self.assertFalse(run["verification"]["passed"])

    def test_cases_are_isolated(self):
        case1 = self.lab.create("memory")
        case2 = self.lab.create("memory")
        self.lab.apply(case1, "restart_payment_worker")
        self.assertEqual(self.lab.probe(case1)["http_status"], 200)
        self.assertEqual(self.lab.probe(case2)["http_status"], 503)
        self.assertTrue(self.lab.apply(case1, "restart_payment_worker")["idempotent"])

    def test_atomic_approval_claim(self):
        store = RunStore(self.directory / "runs.sqlite")
        run = self.investigate("db_pool")
        store.save(run)
        results = []
        def claim():
            try:
                store.claim(run["id"], run["action"]["id"], True, "test")
                results.append("claimed")
            except Conflict:
                results.append("conflict")
        threads = [threading.Thread(target=claim) for _ in range(2)]
        for th in threads: th.start()
        for th in threads: th.join()
        self.assertCountEqual(results, ["claimed", "conflict"])

    def test_persistence(self):
        run = self.investigate("db_pool")
        store = RunStore(self.directory / "runs.sqlite")
        store.save(run)
        self.assertEqual(RunStore(self.directory / "runs.sqlite").get(run["id"]), run)
        self.assertEqual(SQLiteLab(self.directory / "lab.sqlite").probe(run["case_id"])["http_status"], 503)

    def test_api_sandbox_review(self):
        with TestClient(create_app(self.directory, self.lab)) as client:
            run = client.post("/api/runs", json={"scenario":"db_pool","planner":"demo"}).json()
            self.assertEqual(run["status"], "awaiting_approval")
            path = f"/api/runs/{run['id']}/review"
            wrong = client.post(path, json={"action_id":"restore_ledger","approved":True,"reviewer":"Test"})
            self.assertEqual(wrong.status_code, 409)
            body = {"action_id":run["action"]["id"],"approved":True,"reviewer":"Test"}
            response = client.post(path, json=body)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["status"], "resolved")
            self.assertEqual(client.post(path,json=body).status_code,409)
            self.assertEqual(client.get("/").status_code,200)
            self.assertEqual(client.get("/assets/app.js").status_code,200)
            self.assertEqual(client.get("/openapi.json").status_code,200)
            self.assertEqual(client.post("/api/runs", json={"scenario":"memory"},
                                         headers={"Origin":"https://untrusted.example"}).status_code,403)

    def test_api_reject(self):
        with TestClient(create_app(self.directory,self.lab)) as client:
            run = client.post("/api/runs", json={"scenario":"memory"}).json()
            done = client.post(f"/api/runs/{run['id']}/review",
                               json={"action_id":run["action"]["id"],"approved":False,"reviewer":"Test"}).json()
            self.assertEqual(done["status"],"rejected")
            self.assertEqual(self.lab.probe(run["case_id"])["http_status"],503)

    def test_http_lab_returns_actual_status(self):
        with TestClient(build_lab_app(self.lab)) as client:
            case_id = client.post("/cases",json={"scenario":"db_pool"}).json()["case_id"]
            self.assertEqual(client.get(f"/cases/{case_id}/payment").status_code,503)
            client.post(f"/cases/{case_id}/apply",json={"action":"reset_db_pool"})
            self.assertEqual(client.get(f"/cases/{case_id}/payment").status_code,200)
            self.assertIn("sentinel_lab_probes_total 2",client.get("/metrics").text)


class ModelContract(unittest.TestCase):
    def test_ollama_request_and_response_schema(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): return False
            def read(self):
                return json.dumps({"message":{"content":json.dumps({
                    "kind":"investigate","tools":["metrics","logs"],
                    "diagnosis":"unknown","citations":[],"rationale":"Gather evidence"
                })}}).encode()
        with patch("urllib.request.urlopen",return_value=Response()) as mocked:
            result = OllamaPlanner().decide([],[],"Generic payment alert")
            self.assertEqual(result.tools,["metrics","logs"])
            request = mocked.call_args.args[0]
            body = json.loads(request.data)
            self.assertFalse(body["stream"])
            self.assertEqual(body["model"],"olmo2:7b")
            self.assertIn("properties",body["format"])
            self.assertEqual(request.full_url,"http://127.0.0.1:11434/api/chat")


if __name__ == "__main__":
    unittest.main()
