"use strict";
const $ = (id) => document.getElementById(id);
let active = null, history = [], scenarioNames = {}, working = false;
const statusLabels = {
  awaiting_approval: ["Awaiting approval", "warning"], escalated: ["Escalated", "warning"],
  resolved: ["Resolved", "success"], healthy: ["Healthy", "success"],
  rejected: ["Rejected", "neutral"], applying: ["Applying", "warning"],
  failed: ["Verification failed", "danger"], investigating: ["Investigating", "neutral"]
};
const text = (id, value) => $(id).textContent = value;
function node(tag, cls, value) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (value !== undefined) el.textContent = value;
  return el;
}
function status(el, key) {
  const [label, tone] = statusLabels[key] || ["Ready", "neutral"];
  el.textContent = label;
  el.className = "status " + tone;
}
async function request(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
  });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : JSON.stringify(result.detail || result));
  return result;
}
function busy(on) {
  working = on; $("loading").hidden = !on;
  $("start").disabled = on; $("approve").disabled = on; $("reject").disabled = on;
}
function reportError(err) {
  $("error").hidden = false;
  $("error").textContent = err.message || String(err);
}
function clearError() { $("error").hidden = true; }
function displayHistory() {
  const list = $("history"); list.replaceChildren();
  text("history-count", history.length);
  if (!history.length) list.append(node("p","muted","No investigations yet."));
  for (const run of history) {
    const btn = node("button", "history-item" + (active?.id === run.id ? " active" : ""));
    btn.type = "button";
    btn.append(node("strong", "", scenarioNames[run.scenario] || run.scenario || "Incident"));
    const badge = node("span"); status(badge, run.status); btn.append(badge);
    btn.append(node("small", "", new Date(run.created_at).toLocaleString()));
    btn.addEventListener("click", () => { if (!working) render(run); });
    list.append(btn);
  }
}
function render(run) {
  active = run; $("empty").hidden = true; $("workspace").hidden = false;
  status($("status"), run.status);
  text("tool-count", run.evidence.length); text("rounds", run.rounds);
  text("duration", (run.investigation_ms / 1000).toFixed(2) + " s");
  text("mode", run.planner === "ollama" ? "Ollama" : "Demo");
  text("run-id", run.id.slice(0, 10));
  text("diagnosis", run.diagnosis.replaceAll("_", " "));
  text("summary", run.summary);
  $("citations").replaceChildren(...run.citations.map(c => node("span","chip",c)));
  $("review").hidden = run.status !== "awaiting_approval";
  if (run.action) { text("action", run.action.id.replaceAll("_"," ")); text("action-description", run.action.description); }
  $("recovery").hidden = !run.verification;
  if (run.verification) {
    status($("recovery-status"), run.verification.passed ? "resolved" : "failed");
    $("probes").replaceChildren(...run.verification.probes.map((p,i) => node("span","chip","Probe " + (i+1) + ": HTTP " + p.http_status)));
    text("recovery-metrics", "Error rate " + run.verification.metrics.error_rate_pct + "% · p95 latency " + run.verification.metrics.p95_ms + " ms");
  }
  text("evidence-count", run.evidence.length + " observations");
  $("evidence").replaceChildren();
  for (const item of run.evidence) {
    const detail = node("details");
    const summary = node("summary", "", item.id + " — " + item.tool);
    summary.append(node("small", "", item.ok ? item.latency_ms + " ms" : "Failed"));
    detail.append(summary,node("pre","",JSON.stringify(item.data,null,2)));
    $("evidence").append(detail);
  }
  $("trace").replaceChildren();
  for (const step of run.trace) {
    const row = node("div","trace-item");
    row.append(node("strong","",step.kind.replaceAll("_"," ")),node("p","",step.text),node("time","",new Date(step.at).toLocaleTimeString()));
    if (step.evidence_id) row.append(node("div","muted",step.evidence_id));
    $("trace").append(row);
  }
  displayHistory();
}
async function refresh() { history = await request("/api/runs"); displayHistory(); }
$("planner").addEventListener("change", () => text("planner-hint", $("planner").value === "ollama"
  ? "Requires the configured local Ollama model to be running." : "Deterministic baseline, no model download."));
$("launch-form").addEventListener("submit", async (e) => {
  e.preventDefault(); clearError(); busy(true);
  try { const run = await request("/api/runs", {scenario:$("scenario").value,planner:$("planner").value}); await refresh(); render(run); }
  catch(err) { reportError(err); } finally { busy(false); }
});
async function review(approved) {
  if (!active?.action || !$("reviewer").reportValidity()) return;
  busy(true); clearError();
  try {
    const updated = await request("/api/runs/" + active.id + "/review", {action_id:active.action.id,approved,reviewer:$("reviewer").value});
    await refresh(); render(updated);
  } catch(err) { reportError(err); } finally { busy(false); }
}
$("review-form").addEventListener("submit", e => {e.preventDefault();review(true);});
$("reject").addEventListener("click", () => review(false));
(async () => {
  try {
    const scenarios = await request("/api/scenarios");
    for(const s of scenarios) {scenarioNames[s.id]=s.label; const option=node("option","",s.label);option.value=s.id;$("scenario").append(option);}
    await refresh(); if (history.length) render(history[0]);
  } catch(err) { reportError(err); }
})();
