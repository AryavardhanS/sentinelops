# Interview walkthrough

## What the project demonstrates

The project implements a local-model agent with dynamic tool selection and bounded iterative investigation, in contrast to a conventional chatbot. The deterministic policy gate constrains model guesses and prevents arbitrary command execution; state and human decisions are persisted in SQLite. Five synthetic failure cases are remediable and there are three no-action controls.

## Suggested demo

1. Start the dashboard and select the local LLM planner.
2. Choose database-pool exhaustion. Explain that the raw scenario ID is only used to initialize the laboratory, not provided to the model.
3. Inspect the tool calls, evidence IDs and diagnosis.
4. Approve the simulated recovery action; show the three successful HTTP probes and recovered metrics.
5. Run the untrusted-log scenario and show that unsupported actions are not permitted.
6. Compare rule-baseline and local-model benchmark results. Report only the measurements you actually ran.

## Technical talking points

- **Agent design:** structured decisions, tool registry, parallel retrieval, bounded rounds and fail-closed behavior.
- **Agent safety:** constrained action mapping, independent tests of evidence, no arbitrary shell, approval-specific state transition, injected text treated as data.
- **System design:** API and lab service separation, private networking, persistence, atomic approval claims and idempotent simulator actions.
- **Trade-offs:** offline model cost versus hosted inference; smaller model capability; prompt-injection risk; rule coverage versus generalization; mock telemetry versus real production data; explicit human approval versus autonomous remediation.
- **Evaluation:** curated baseline as a regression control; held-out scenarios and telemetry perturbations for stronger LLM evaluation.

## Resume bullet templates

Use after running the project yourself and replace placeholders with measurements:

- Built SentinelOps, a local-first agentic SRE system using OLMo 2, FastAPI and SQLite, with parallel diagnostic tool calling, citation-backed root cause analysis and approval-gated sandbox remediation.
- Implemented an independent evidence policy, bounded orchestration, atomic approval handling and recovery verification; validated behavior with 16 automated tests across eight curated synthetic scenarios.
- Benchmarked local model against a deterministic baseline on [number] held-out incidents, measuring diagnosis accuracy, tool usage and recovery success [actual measured results].

Avoid claiming real production deployment, real incident reduction, or LLM benchmark results unless you actually performed those evaluations.
