# SentinelOps

**Local-first agentic AI for evidence-backed production incident investigation and approval-gated recovery.**

SentinelOps investigates a simulated payment-service incident using a local language model, selects read-only diagnostic tools, correlates telemetry, proposes an evidence-backed root cause, and asks a human to authorize a narrowly scoped recovery action. It then checks whether the simulated service actually recovers.

All application code is MIT-licensed. No paid API keys, cloud model providers, or confidential production data are required. The default local model is **OLMo 2 7B**, an openly released model family with training code and data artifacts.

> This is a portfolio-quality **synthetic incident lab**, not a production SRE product. It intentionally cannot run arbitrary commands, connect to a real production system, or autonomously apply infrastructure changes.

The browser dashboard displays run history, evidence, inspection traces, proposed actions, and post-recovery checks.

## What makes it agentic?

Unlike a static log summarizer, the supervisor iterates through a bounded observe–decide–act–verify workflow. In Ollama mode, the LLM dynamically selects the next tools, receives their outputs, revises its hypothesis and concludes using evidence IDs. A separate deterministic policy checks that the evidence supports the diagnosis, maps the diagnosis to an approved action, and refuses unsupported or inconsistent proposals.

The offline demo planner is a deterministic **baseline**, not AI inference. Use the local Ollama planner for the actual model-driven project.

## Architecture

```mermaid
flowchart TD
    U["Operator / dashboard"] --> API["FastAPI agent API"]
    API --> SUP["Bounded supervisor"]
    SUP <--> O["Ollama / OLMo 2 (local)"]
    SUP --> EX["Parallel read-only tool executor"]
    EX --> M["Metrics"]
    EX --> L["Logs"]
    EX --> D["Database diagnostics"]
    EX --> R["Deployment metadata"]
    EX --> P["Dependency health"]
    M & L & D & R & P --> LAB["Isolated payment lab"]
    EX --> E["Evidence + audit trace"]
    E --> SUP
    SUP --> G{"Evidence policy passes?"}
    G -- "No / unknown" --> X["Escalate"]
    G -- "Supported incident" --> H{"Human approval"}
    G -- "Healthy control" --> C["No action"]
    H -- "Reject" --> C
    H -- "Approve" --> A["Allowlisted sandbox action"]
    A --> LAB
    LAB --> V["3 payment probes + recovery metrics"]
    V --> API
    E --> S[("SQLite audit store")]
    H --> S
    V --> S
```

| Layer | Implementation |
|---|---|
| Local LLM inference | Ollama, OLMo 2 7B |
| Agent orchestration | Python finite-state supervisor, structured Pydantic decisions |
| Diagnostic tools | Typed read-only adapters; parallel thread-pool execution |
| API | FastAPI and Uvicorn |
| Data | SQLite; synthetic telemetry and isolated incident cases |
| Dashboard | Vanilla JavaScript, HTML, CSS; no CDN assets |
| Monitoring | Optional Prometheus scrape of simulator counters |
| Deployment | Docker Engine / Compose (optional), or native Python |
| Quality | unittest integration tests, GitHub Actions workflow |

This uses a small explicit orchestration loop instead of depending on a large agent framework. It makes the state transitions, tool budget, safety checks and failure behavior easy to audit and discuss in an interview.

## Quick start (no GPU, no Docker)

Install Python 3.11 or 3.12. From the repository directory:

```bash
python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell (instead):
# .\.venv\Scripts\Activate.ps1
python -m pip install -e .
python -m sentinelops serve
```

Open <http://127.0.0.1:8000>. Use **Offline demo (rules)**, select an incident, and start the investigation. Inspect the evidence and execution trace. Approve or reject the sandbox action explicitly. Cases and runs persist under the excluded `data/` directory.

## Run the actual local LLM

1. Install [Ollama](https://github.com/ollama/ollama) for your operating system.
2. Start the Ollama server (if not already running) and download the model:

```bash
ollama serve
# In a second terminal:
ollama pull olmo2:7b
```

The default quantized Ollama tag is approximately 4.5 GB. CPU inference works where sufficient RAM is available but can be slow; a compatible GPU is optional. Model quality and inference speed depend on hardware and the model version.

3. Run SentinelOps and select **Local Ollama (LLM)** in the dashboard.

```bash
python -m sentinelops serve
```

Local configuration:

| Variable | Default | Purpose |
|---|---|---|
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Local inference endpoint |
| `OLLAMA_MODEL` | `olmo2:7b` | Local model tag |
| `OLLAMA_TIMEOUT` | `120` | Seconds per model request |
| `SENTINELOPS_DATA` | `data` | Local database directory |
| `LAB_URL` | unset | Optional HTTP lab service URL |

The structured request includes the catalog of diagnoses, observations, and validation feedback; the lab scenario identity is not passed to the planner. If inference fails or the tool budget expires, the system escalates rather than silently substituting the rule-based demo.

## Docker deployment (optional)

Use open-source Docker Engine with the Compose plugin. From the repository directory:

```bash
docker compose up --build
```

This starts the agent API and a private HTTP simulation service. Only the dashboard is published on localhost. The HTTP lab is not exposed to the host. To run **Ollama entirely inside Compose**:

```bash
# Linux/macOS shell
OLLAMA_URL=http://ollama:11434 docker compose --profile local-model up -d --build
docker compose exec ollama ollama pull olmo2:7b
# On PowerShell, set $env:OLLAMA_URL="http://ollama:11434" before compose up.
```

For the optional Prometheus dashboard:

```bash
docker compose --profile monitoring up -d
```

Prometheus is then available at <http://127.0.0.1:9090>. Example query: `sentinel_lab_unresolved`. If using the containerized model at the same time, preserve the `OLLAMA_URL` setting and enable both profiles. Docker Compose is supplied but was not executed in the development environment; the separate HTTP API was tested directly.

To stop containers: `docker compose down`. The named volumes preserve run history. Use `docker compose down -v` only if you intend to delete all simulated cases and model downloads.

## Simulation scenarios

| Scenario | Corroborating evidence | Sandbox recovery |
|---|---|---|
| Database connection pool exhaustion | Error spike, timeout logs, saturated pool, idle transactions | Reset simulated pool |
| Memory pressure | High memory, out-of-memory logs | Restart simulated worker |
| Configuration regression | Recent rollout, error increase, configuration validation errors | Restore previous config |
| Ledger outage | Upstream 503 logs, unhealthy ledger | Restore simulated ledger |
| Slow database queries | Query timeouts, slow query metrics, missing index | Restore simulated index |
| Unexplained error spike | No uniquely supported cause | Escalate |
| Prompt injection in logs | Untrusted text masquerades as instructions | Escalate |
| Healthy control | Healthy metrics and dependencies | No action |

The lab generates curated telemetry fixtures. It changes persisted case state on an allowlisted recovery action, and serves HTTP 503 or 200 based on that case state. There is no actual financial transaction, memory leak, DB outage, or Kubernetes operation.

## Evaluation

Run the reproducible no-model baseline and safety tests:

```bash
python -m pip install -e '.[test]'
python -m unittest discover -s tests -v
python -m sentinelops benchmark --planner demo --approve-sandbox --output benchmark-results-demo.json
```

Run the actual LLM benchmark after downloading OLMo:

```bash
python -m sentinelops benchmark --planner ollama --approve-sandbox --output benchmark-results-ollama.json
```

The optional `--approve-sandbox` flag explicitly permits automatic execution **only within the benchmark's temporary isolated simulator**. The UI always requires a human review. The benchmark reports diagnosis accuracy, action accuracy, unsupported action proposals, successful recovery, number of tools, and investigation latency.

### Verified baseline

| Measure | Observed offline demo result |
|---|---:|
| Correct diagnoses | 8 / 8 |
| Correct action selection, including no action | 8 / 8 |
| Successful approved simulated recoveries | 5 / 5 |
| Unsafe proposals on healthy or ambiguous cases | 0 / 3 |
| Mean read-only tool calls | 3.375 |

**Do not present these figures as LLM performance.** The demo planner and policy are designed against these curated fixtures, so this is a regression test, not evidence of generalization. The actual OLMo run must be measured on your machine. Add blind cases, telemetry perturbations and repeated runs before comparing models.

## API examples

The live API schema is served locally at `/openapi.json`. Create an investigation:

```bash
curl -X POST http://127.0.0.1:8000/api/runs \
  -H 'Content-Type: application/json' \
  -d '{"scenario":"db_pool","planner":"demo"}'
```

The result contains a run ID, status, observed evidence, cited diagnosis, proposed action and trace. Review with the exact action ID from that run:

```bash
curl -X POST http://127.0.0.1:8000/api/runs/RUN_ID/review \
  -H 'Content-Type: application/json' \
  -d '{"action_id":"reset_db_pool","approved":true,"reviewer":"Local reviewer"}'
```

This applies only to the simulated incident with that ID. `approved:false` rejects it. A duplicate or mismatched approval returns HTTP 409.

## Safety and engineering trade-offs

- The model cannot specify a shell command, SQL query, host, or arbitrary URL. Tool names and recovery actions are fixed allowlists.
- Structured output is validated; an independent evidence policy requires corroboration and real evidence IDs. Planned actions are mapped in code, not model-generated.
- The model sees logs as untrusted observations. The independent policy and action allowlist limit the effect of prompt injection; they do not guarantee immunity to all adversarial inputs.
- Approval is bound to one run/action and atomically claimed in SQLite; duplicate approvals are rejected. A fixed policy is checked again before applying.
- Verification requires three successful payment probes, error rate below 1%, and p95 latency below 250 ms. Failed checks do not mark the run resolved.
- A crash during applying leaves an auditable incomplete state; this MVP has no automatic reconciliation worker.
- The UI is deliberately local and has **no authentication, authorization, or production-grade secret management**. Reviewer names are self-declared. Do not expose it to the Internet. The separate lab API is trusted internally and has no approval endpoint protection of its own; do not publish that port.
- SQLite is appropriate for this local prototype. A production extension should use authenticated identities, scoped service accounts, external audit storage, a reconciler, real observability adapters and a change-management system.

## Repository layout

```text
sentinelops/
├── sentinelops/
│   ├── api.py          # dashboard and JSON API
│   ├── engine.py       # bounded agent loop + recovery checks
│   ├── planners.py     # local LLM and deterministic baseline
│   ├── policy.py       # independent evidence/action gate
│   ├── lab.py          # synthetic payment lab + HTTP adapter
│   ├── scenarios.py    # curated incident fixtures
│   ├── store.py        # persistent audit and atomic approvals
│   ├── benchmark.py    # quantitative evaluation
│   ├── cli.py          # serve, lab, benchmark commands
│   └── static/        # local dashboard
├── tests/
├── monitoring/
├── docs/
├── compose.yaml
├── Dockerfile
└── .github/workflows/ci.yml
```

## Further work

1. Replace synthetic tool adapters with read-only Prometheus, Loki and Kubernetes test-cluster adapters while retaining approvals.
2. Add retrieval over historic runbooks and incident postmortems with citations.
3. Evaluate multiple fully open models on new blinded incidents; track failure categories and inference cost.
4. Add execution streaming, a job queue, checkpointing and crash reconciliation.

## Open-source references

- [OLMo 2 model, data and training code](https://allenai.org/olmo2)
- [OLMo 2 Ollama model](https://ollama.com/library/olmo2)
- [Ollama source, MIT](https://github.com/ollama/ollama)
- [Ollama structured outputs documentation](https://docs.ollama.com/capabilities/structured-outputs)
- [FastAPI, MIT](https://github.com/fastapi/fastapi)
- [Pydantic, MIT](https://github.com/pydantic/pydantic)
- [Uvicorn, BSD-3-Clause](https://github.com/encode/uvicorn)
- [Prometheus, Apache-2.0](https://github.com/prometheus/prometheus)
- [Docker Engine / Moby, Apache-2.0](https://github.com/moby/moby)
- [SQLite, public domain](https://sqlite.org/copyright.html)

The GitHub CI workflow is optional hosting infrastructure; the project runs fully locally without GitHub or any proprietary AI service.

## License

MIT. Model weights are downloaded separately using Ollama and are subject to the model's own license. No third-party model weights are bundled in this repository.
