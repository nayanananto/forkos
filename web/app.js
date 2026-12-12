"use strict";

const byId = id => document.getElementById(id);
const find = (root, selector) => root.querySelector(selector);
const runForm = byId("run-form");
const caseSelect = byId("case-select");
const modeSelect = byId("mode-select");
const seedInput = byId("seed-input");
const startButton = byId("start-button");
const applyButton = byId("apply-button");
const eventFilter = byId("event-filter");
const timelineList = byId("timeline-list");
const timelineScroll = byId("timeline-scroll");
const historyList = byId("history-list");
const tabList = byId("workspace-tabs");
const tabButtons = Array.from(tabList.querySelectorAll('[role="tab"]'));
const liveMode = byId("live-mode");
const livePresetButtons = Array.from(document.querySelectorAll(".live-presets button"));
const liveProfileInput = byId("live-profile");
const profileSubmit = byId("profile-submit");
const liveOpenButton = byId("live-open");
const seedRangeMessage = "Enter a whole-number seed from 0 to 4,294,967,295.";
const profileSizeLimit = 4096;
const sampleProfile = { kind: "changes", target: "mixed", intensity: 6 };
const reportKinds = new Set(["report_missing_field", "report_wrong_type", "report_stale"]);
const profileKinds = ["changes", "missing", "unattributed", ...reportKinds];
const profileTargets = ["docs", "projects", "mixed"];
const liveCaseNames = new Map([
  ["live_changes", "Live file changes"],
  ["live_missing", "Live missing files"],
  ["live_unattributed", "Live unattributed changes"],
  ["live_report_missing_field", "Missing report field"],
  ["live_report_wrong_type", "Wrong report field type"],
  ["live_report_stale", "Stale report version"]
]);
const liveEventLabels = { job: "Job", alert: "Alert", action: "Action" };

const runStates = {
  queued: ["Queued", "neutral"],
  investigating: ["Investigating", "info"],
  waiting_approval: ["Awaiting approval", "warning"],
  completed: ["Completed", "success"],
  needs_review: ["Needs review", "warning"],
  failed: ["Failed", "danger"]
};

const outcomeLabels = {
  normal: "Normal activity",
  recovered: "Recovered",
  review: "Needs review"
};

const fileStates = {
  baseline: ["Baseline", "neutral"],
  updated: ["Updated", "info"],
  affected: ["Affected", "danger"],
  restored: ["Restored", "success"],
  quarantined: ["Quarantined", "warning"],
  removed: ["Removed", "success"]
};

const workerStates = {
  running: ["Running", "success"],
  paused: ["Paused", "warning"],
  exited: ["Exited", "neutral"]
};

const jobOutputStates = {
  healthy: ["Output healthy", "success"],
  blocked: ["Output blocked", "warning"],
  starting: ["Output starting", "neutral"]
};

const reportPipeline = ["Report Source", "Snapshot Sync", "Validator", "Index Worker", "Search Service"];
const reportDownstream = reportPipeline.slice(1);
const legacyReportDownstream = ["Snapshot Sync", "Index Worker"];
const pipelineOrder = new Map(reportPipeline.map((name, index) => [name, index]));
const activeLiveStates = new Set(["queued", "investigating", "waiting_approval"]);

const eventLabels = {
  system: "System",
  alert: "Alert",
  tool: "Tool",
  evidence: "Evidence",
  decision: "Decision",
  recovery: "Recovery",
  error: "Error"
};

const metricIds = {
  changed_files: "metric-changed",
  affected_files: "metric-affected",
  paused_processes: "metric-paused",
  healthy_processes: "metric-healthy",
  blocked_writes: "metric-blocked",
  restored_files: "metric-restored"
};

const caseNames = new Map();
const rowSnapshots = new WeakMap();
const dateFormat = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short"
});

let config = null;
let currentRun = null;
let history = [];
let historyMessage = "Loading recent runs…";
let historyError = "";
let historyRevision = 0;
let pollRevision = 0;
let pollTimer;
let configuring = false;
let starting = false;
let opening = false;
let applying = false;
let noticeSource = "";
let recoveryError = "";
let liveWorkspace = null;
let liveConnection = "connecting";
let livePollRevision = 0;
let livePollTimer;
let injecting = false;
let uploadedProfile = null;

function write(node, value) {
  const content = String(value ?? "");
  if (node.textContent !== content) {
    node.textContent = content;
  }
}

function setBadge(element, [label, tone]) {
  write(element, label);
  element.dataset.tone = tone;
}

function pidLabel(pid) {
  return Number.isInteger(pid) && pid > 0 ? "PID " + pid : "";
}

function simulatorLabel(source) {
  if (source?.simulator === "WireMock") {
    return [source.simulator, source.simulator_version].filter(Boolean).join(" ");
  }
  return source?.simulator === "Local fixture" ? "Local fixture" : "";
}

function caseLabel(id) {
  return caseNames.get(id) || liveCaseNames.get(id) || id || "Unknown case";
}

function modeLabel(mode) {
  return mode === "live" ? "Live LLM" : "Scripted reference";
}

function runPath(id) {
  return "/api/runs/" + encodeURIComponent(id);
}

function isActive(run) {
  return run?.status === "queued" || run?.status === "investigating";
}

function isApprovalReady(run) {
  return run?.status === "waiting_approval" && run.recovery?.state === "staged";
}

function showNotice(message, source, tone = "danger") {
  noticeSource = source;
  const notice = byId("run-notice");
  notice.hidden = false;
  notice.dataset.tone = tone;
  write(byId("notice-message"), message);
  byId("retry-button").hidden = source !== "config";
}

function clearNotice(source) {
  if (!source || noticeSource === source) {
    noticeSource = "";
    byId("run-notice").hidden = true;
    write(byId("notice-message"), "");
  }
}

async function requestJson(url, data, signal) {
  const options = { cache: "no-store", signal };
  if (data !== undefined) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(data);
  }

  const response = await fetch(url, options);
  const body = await response.json().catch(() => null);

  if (!response.ok) {
    const message = [body?.error, body?.message, body?.detail].find(value => typeof value === "string" && value);
    throw new Error(message || "The server returned HTTP " + response.status + ".");
  }
  if (body === null) {
    throw new Error("The server response could not be read.");
  }
  return body;
}

function errorMessage(prefix, error) {
  if (error instanceof TypeError) {
    return prefix + " The console could not reach the local server.";
  }
  return prefix + (error.message ? " " + error.message : "");
}

function renderActions() {
  const busy = starting || opening || applying || injecting;
  caseSelect.disabled = !config || starting;
  modeSelect.disabled = !config || starting;
  liveMode.disabled = !config;
  seedInput.disabled = !config || starting;
  startButton.disabled = !config || busy;
  startButton.dataset.busy = String(starting);
  write(byId("start-label"), starting ? "Starting…" : "Start run");

  const exportLink = byId("export-link");
  if (currentRun) {
    exportLink.href = runPath(currentRun.id) + "/export";
    exportLink.removeAttribute("aria-disabled");
  } else {
    exportLink.removeAttribute("href");
    exportLink.setAttribute("aria-disabled", "true");
  }
  renderLiveActions();
}

async function loadConfig() {
  if (configuring) return;

  configuring = true;
  byId("retry-button").disabled = true;
  try {
    const response = await requestJson("/api/config");
    caseNames.clear();
    for (const item of response.cases) {
      caseNames.set(item.id, item.label);
    }
    const choices = response.cases.map(item => new Option(item.label, item.id));
    caseSelect.replaceChildren(...choices);
    if (caseNames.has("incident")) {
      caseSelect.value = "incident";
    }

    config = response;
    const liveOption = modeSelect.querySelector('option[value="live"]');
    liveOption.disabled = !config.llm_available;
    liveMode.querySelector('option[value="live"]').disabled = !config.llm_available;
    modeSelect.value = config.llm_available ? config.default_mode : "demo";
    liveMode.value = modeSelect.value;

    const engine = byId("engine-state");
    engine.dataset.tone = config.llm_available ? "success" : "neutral";
    engine.title = config.llm_available ? config.model : "Scripted reference runs are available.";
    write(byId("engine-label"), config.llm_available ? "Live model configured" : "Scripted reference only");
    clearNotice("config");
  } catch (error) {
    byId("engine-state").dataset.tone = "danger";
    write(byId("engine-label"), "Server unavailable");
    caseSelect.replaceChildren(new Option("Cases unavailable", ""));
    showNotice(errorMessage("Could not load run controls.", error), "config");
  } finally {
    configuring = false;
    byId("retry-button").disabled = false;
    renderActions();
    renderSession();
    renderHistory();
  }
}

function syncRows(container, items, templateId, getKey, update) {
  const template = byId(templateId);
  const existing = new Map(Array.from(container.children, row => [row.dataset.recordKey, row]));
  let cursor = container.firstElementChild;

  for (const item of items) {
    const key = String(getKey(item));
    const row = existing.get(key) || template.content.firstElementChild.cloneNode(true);
    row.dataset.recordKey = key;

    if (row !== cursor) {
      container.insertBefore(row, cursor);
    }

    const snapshot = JSON.stringify(item);
    if (rowSnapshots.get(row) !== snapshot) {
      update(row, item);
      rowSnapshots.set(row, snapshot);
    }

    existing.delete(key);
    cursor = row.nextElementSibling;
  }

  for (const row of existing.values()) {
    row.remove();
  }
}

function reportRestriction() {
  if (liveConnection === "connecting") return "Checking the Linux guest connection…";
  if (liveConnection === "disconnected") return "Reconnect to the workspace to use report input incidents.";
  if (!liveWorkspace?.guest?.configured) return "Report input incidents require a configured Linux guest.";
  if (!liveWorkspace.guest.online) return "Reconnect the Linux guest to use report input incidents.";
  const jobs = liveWorkspace.jobs ?? [];
  if (!activeLiveStates.has(liveWorkspace.active_status) && !isActive(currentRun)
      && jobs.some(job => job.name === "Report Source")
      && jobs.some(job => job.status !== "running" || job.output_state !== "healthy")) {
    return "Wait for the Linux workers to report healthy output.";
  }
  return "";
}

function canInject(kind) {
  return Boolean(config) && liveConnection === "connected"
    && !(liveWorkspace?.guest?.configured && !liveWorkspace.guest.online)
    && (!reportKinds.has(kind) || !reportRestriction())
    && !activeLiveStates.has(liveWorkspace?.active_status)
    && !starting && !opening && !applying && !injecting && !isActive(currentRun);
}

function renderLiveActions() {
  const restriction = reportRestriction();
  for (const button of livePresetButtons) {
    button.setAttribute("aria-disabled", String(!canInject(button.dataset.kind)));
  }
  profileSubmit.setAttribute("aria-disabled", String(!uploadedProfile || !canInject(uploadedProfile.kind)));

  const waiting = liveWorkspace?.active_status === "waiting_approval";
  const active = liveWorkspace?.active_run_id;
  const recent = liveWorkspace?.last_run_id;
  const moveFocus = !active && !recent && document.activeElement === liveOpenButton;
  liveOpenButton.hidden = !active && !recent;
  if (moveFocus) (liveMode.disabled ? byId("live-heading") : liveMode).focus();
  write(liveOpenButton, waiting ? "Review recovery" : active ? "View live incident" : "View last live incident");
  liveOpenButton.setAttribute("aria-disabled", String(starting || opening || applying || injecting));

  let status = ["Connecting", "neutral"];
  let detail = "";
  if (liveConnection === "disconnected") {
    status = ["Disconnected", "danger"];
    detail = liveWorkspace
      ? "Showing the last scheduler update. Reconnecting automatically."
      : "Reconnecting to the scheduler automatically.";
  } else if (liveWorkspace?.guest?.configured && !liveWorkspace.guest.online) {
    status = ["Guest offline", "danger"];
    detail = "A connected Linux guest is required for live injection.";
  } else if (injecting) {
    status = ["Injecting", "info"];
  } else if (applying) {
    status = ["Applying recovery", "info"];
  } else if (starting || opening) {
    status = [starting ? "Starting replay" : "Opening run", "info"];
  } else if (waiting) {
    status = ["Awaiting approval", "warning"];
    detail = "Review recovery before injecting another incident.";
  } else if (liveWorkspace?.active_status === "queued" || liveWorkspace?.active_status === "investigating") {
    status = runStates[liveWorkspace.active_status];
    detail = "A live incident is in progress.";
  } else if (isActive(currentRun)) {
    status = ["Replay in progress", "info"];
  } else if (liveConnection === "connected") {
    status = config ? ["Ready", "success"] : ["Connected", "success"];
    if (!config) detail = configuring ? "Loading run controls…" : "Retry the connection in Run replay to enable injection.";
  }
  setBadge(byId("live-state"), status);
  write(byId("live-state-detail"), detail);
  const unavailable = !canInject() ? detail || status[0] : "";
  write(byId("live-report-help"), restriction || unavailable || "These incidents change the input consumed by the report pipeline.");
  const uploadRestriction = reportKinds.has(uploadedProfile?.kind) ? restriction : "";
  write(byId("profile-help"), (uploadedProfile && (uploadRestriction || unavailable)) || "Use a JSON file up to 4 KB.");
}

function renderLiveWorkspace() {
  const guest = liveWorkspace?.guest;
  write(byId("workspace-environment"), guest?.configured ? "Linux guest" : liveWorkspace ? "Simulated workspace" : "Incident lab");
  let guestDetail = "Waiting for workspace details…";
  if (guest?.configured) {
    let status = guest.online ? "Linux guest online" : "Linux guest offline";
    if (liveConnection === "disconnected") status = "Linux guest (last reported)";
    guestDetail = [status, guest.distribution, guest.kernel && "Kernel " + guest.kernel].filter(Boolean).join(" · ");
  } else if (liveWorkspace) {
    guestDetail = "Simulated workspace";
  } else if (liveConnection === "disconnected") {
    guestDetail = "Workspace details unavailable.";
  }
  write(byId("guest-detail"), guestDetail);
  const simulator = byId("live-simulator");
  const source = simulatorLabel(guest);
  write(find(simulator, "strong"), source);
  simulator.hidden = !source;

  let jobs = liveWorkspace?.jobs ?? [];
  const hasPipeline = Boolean(guest?.configured && jobs.some(job => job.name === "Report Source"));
  if (hasPipeline) {
    jobs = [...jobs].sort((first, second) =>
      (pipelineOrder.get(first.name) ?? reportPipeline.length) - (pipelineOrder.get(second.name) ?? reportPipeline.length));
  }
  const jobList = byId("live-jobs");
  jobList.dataset.pipeline = String(hasPipeline);
  byId("live-pipeline-label").hidden = !hasPipeline;
  write(byId("scheduler-tick"), liveWorkspace?.tick ?? "—");
  syncRows(jobList, jobs, "live-job-template", job => job.id, (row, job) => {
    row.classList.toggle("live-job-independent", job.name === "Notes Editor");
    write(find(row, ".live-job-name"), job.name);
    setBadge(find(row, ".live-job-state"), workerStates[job.status] || [job.status, "neutral"]);
    const output = find(row, ".live-job-output");
    const outputState = jobOutputStates[job.output_state];
    output.hidden = !outputState;
    if (outputState) setBadge(output, outputState);
    const result = find(row, ".live-job-result");
    result.dataset.tone = job.output_state === "blocked" ? "warning" : "neutral";
    write(result, job.reason || job.last_result || "Waiting for the first cycle.");
    const input = find(row, ".live-job-input");
    input.hidden = !job.input_path;
    write(find(input, "code"), job.input_path);
    const cycles = job.runs + (job.runs === 1 ? " cycle completed" : " cycles completed");
    write(find(row, ".live-job-count"), [pidLabel(job.pid), cycles].filter(Boolean).join(" · "));
  });
  jobList.hidden = jobs.length === 0;
  const jobsEmpty = byId("live-jobs-empty");
  jobsEmpty.hidden = !jobList.hidden;
  write(jobsEmpty, liveConnection === "disconnected" ? "No scheduler data available." : "Waiting for scheduler activity…");

  const events = liveWorkspace?.events.slice(0, 3) ?? [];
  const eventList = byId("live-events");
  syncRows(eventList, events, "live-event-template",
    event => JSON.stringify([event.tick, event.kind, event.title, event.detail]), (row, event) => {
      row.dataset.kind = event.kind;
      write(find(row, ".event-kind"), liveEventLabels[event.kind] || event.kind);
      write(find(row, ".event-tick"), "Tick " + event.tick);
      write(find(row, ".event-title"), event.title);
      const detail = find(row, ".event-detail");
      write(detail, event.detail);
      detail.hidden = !event.detail;
    });
  eventList.hidden = events.length === 0;
  byId("live-events-empty").hidden = !eventList.hidden;
  renderLiveActions();
}

function restartLivePoll() {
  const revision = ++livePollRevision;
  clearTimeout(livePollTimer);
  livePollTimer = setTimeout(() => pollLiveWorkspace(revision), 0);
}

async function pollLiveWorkspace(revision) {
  try {
    const workspace = await requestJson("/api/live", undefined, AbortSignal.timeout(6000));
    if (revision !== livePollRevision) return;
    liveWorkspace = workspace;
    liveConnection = "connected";
  } catch {
    if (revision !== livePollRevision) return;
    liveConnection = "disconnected";
  }
  renderLiveWorkspace();
  const delay = liveConnection === "connected" ? 1000 : 2200;
  livePollTimer = setTimeout(() => pollLiveWorkspace(revision), delay);
}

function parseIncidentProfile(text) {
  let profile;
  try {
    profile = JSON.parse(text);
  } catch {
    throw new Error("The file contains invalid JSON. Download the sample for the expected format.");
  }
  if (!profile || typeof profile !== "object" || Array.isArray(profile)
      || Object.keys(profile).length !== 3 || !["kind", "target", "intensity"].every(key => Object.hasOwn(profile, key))) {
    throw new Error("Include exactly three fields: kind, target and intensity.");
  }
  if (!profileKinds.includes(profile.kind)) {
    throw new Error("Choose a supported kind from " + profileKinds.join(", ") + ".");
  }
  if (!profileTargets.includes(profile.target)) {
    throw new Error("Set target to docs, projects or mixed.");
  }
  if (!Number.isInteger(profile.intensity) || profile.intensity < 3 || profile.intensity > 12) {
    throw new Error("Set intensity to a whole number from 3 to 12.");
  }
  return profile;
}

function showProfileError(message) {
  if (message) {
    liveProfileInput.setAttribute("aria-invalid", "true");
  } else {
    liveProfileInput.removeAttribute("aria-invalid");
  }
  write(byId("profile-error"), message);
}

async function loadIncidentProfile() {
  const file = liveProfileInput.files[0];
  uploadedProfile = null;
  showProfileError("");
  renderLiveActions();
  if (!file) return;
  if (file.size > profileSizeLimit) {
    showProfileError("Choose a JSON file no larger than 4 KB.");
    return;
  }

  let content;
  try {
    content = await file.text();
  } catch {
    if (liveProfileInput.files[0] === file) showProfileError("The file could not be read. Choose it again.");
    return;
  }
  if (liveProfileInput.files[0] !== file) return;

  try {
    uploadedProfile = parseIncidentProfile(content);
  } catch (error) {
    showProfileError(error.message);
  }
  renderLiveActions();
}

function showLiveFeedback(message, tone = "info") {
  const feedback = byId("live-feedback");
  feedback.dataset.tone = tone;
  write(feedback, message);
}

async function injectIncident(profile) {
  if (!profile || !canInject(profile.kind)) return;

  injecting = true;
  stopPolling();
  clearNotice();
  showLiveFeedback("");
  renderActions();
  renderRecovery();
  try {
    const run = await requestJson("/api/live/inject", { ...profile, mode: liveMode.value });
    liveWorkspace.active_run_id = run.id;
    liveWorkspace.active_status = run.status;
    liveWorkspace.last_run_id = run.id;
    setRun(run);
    showLiveFeedback(reportKinds.has(profile.kind)
      ? "Report scenario injected."
      : "Incident injected.");
    void refreshHistory();
  } catch (error) {
    showLiveFeedback(errorMessage("Could not inject the incident.", error), "danger");
  } finally {
    injecting = false;
    renderActions();
    renderRecovery();
    restartLivePoll();
    schedulePoll();
  }
}

function renderSession() {
  const state = byId("run-status");
  const metadata = byId("run-meta");
  const summary = byId("run-summary");

  if (currentRun) {
    setBadge(state, runStates[currentRun.status] || ["Unknown state", "neutral"]);
    const parts = [caseLabel(currentRun.case), modeLabel(currentRun.mode)];
    if (currentRun.mode === "live" && currentRun.model) parts.push(currentRun.model);
    if (currentRun.seed !== null && currentRun.seed !== undefined) parts.push("Seed " + currentRun.seed);
    if (outcomeLabels[currentRun.outcome]) parts.push(outcomeLabels[currentRun.outcome]);

    write(metadata, parts.join(" · "));
    write(summary, currentRun.summary);
    summary.hidden = !currentRun.summary;
  } else {
    setBadge(state, ["Ready", "neutral"]);
    write(metadata, "Inject an incident or start a replay to begin.");
    summary.hidden = true;
  }

  for (const [key, id] of Object.entries(metricIds)) {
    const value = currentRun?.stats?.[key] ?? 0;
    const metric = byId(id);
    write(metric, value);
    metric.parentElement.dataset.active = String(value > 0);
  }
}

function renderResponsePhase(phase, state, detail, proof = "") {
  setBadge(byId(phase + "-status"), state);
  write(byId(phase + "-detail"), detail);
  const evidence = byId(phase + "-proof");
  write(evidence, proof);
  evidence.hidden = !proof;
}

function countedEvidence(count, singular, plural) {
  return Number.isInteger(count) ? count + " " + (count === 1 ? singular : plural) : "";
}

function linuxControlRegained(control) {
  return control.verified === true && control.process_state === "exited" && control.artifact === "removed"
    && control.healthy_jobs > 0 && control.healthy_progress > 0;
}

function reportSearchProof(control) {
  if (!control?.search_query || !Number.isInteger(control.search_matches) || control.search_matches < 0) return "";
  const matches = countedEvidence(control.search_matches, "match", "matches");
  return "Search proof · “" + control.search_query + "” returned " + matches + ".";
}

function reportOutputsVerified(control) {
  const outputs = control.restored_outputs ?? [];
  const fullPipeline = control.monitor_job === "Validator" || outputs.includes("Search Service")
    || Boolean(control.search_query);
  const required = fullPipeline ? reportDownstream : legacyReportDownstream;
  return control.verified === true && required.every(name => outputs.includes(name));
}

function renderReportResponse(control, pending, ready, collecting) {
  const monitorJob = control.monitor_job || "Snapshot Sync";
  let monitor = pending;
  let monitorDetail = collecting ? "Waiting for the monitor to check " + monitorJob + " output." : "No monitor alert was recorded.";
  if (control.alerted) {
    monitor = ["Missing output detected", "warning"];
    monitorDetail = monitorJob + " was running when the monitor detected two missed output cycles.";
  }
  renderResponsePhase("investigate", monitor, monitorDetail, pidLabel(control.pid));

  const diagnosed = control.alerted && Boolean(control.fault);
  const diagnosis = diagnosed ? ["Invalid input", "warning"] : pending;
  let diagnosisDetail = "No input diagnosis was recorded.";
  if (diagnosed) diagnosisDetail = control.fault;
  else if (control.alerted && collecting) diagnosisDetail = "Inspecting the report input.";
  else if (collecting) diagnosisDetail = "Report validation begins after the monitor alert.";
  const source = simulatorLabel(control);
  const inputEvidence = [source, control.input_path, control.evidence_id && "Evidence " + control.evidence_id]
    .filter(Boolean).join(" · ");
  renderResponsePhase("contain", diagnosis, diagnosisDetail, inputEvidence);

  const quarantined = control.artifact === "quarantined";
  const quarantine = quarantined ? ["Quarantined", "warning"] : pending;
  const quarantineDetail = quarantined ? "The faulty report is held in quarantine." : collecting
    ? "Waiting for a report quarantine receipt." : "No report quarantine was recorded.";
  const receipt = currentRun.quarantine?.find(entry => entry.id === control.artifact_id);
  const quarantineProof = [receipt?.path, control.artifact_id && "Artifact " + control.artifact_id]
    .filter(Boolean).join(" · ");
  renderResponsePhase("remove", quarantine, quarantineDetail, quarantineProof);

  const verified = reportOutputsVerified(control);
  const outputs = control.restored_outputs ?? [];
  let verification = pending;
  let detail = "No downstream verification was recorded.";
  if (verified) {
    verification = [countedEvidence(outputs.length, "output verified", "outputs verified"), "success"];
    detail = "Fresh output confirmed from " + outputs.join(", ") + ".";
  } else if (currentRun.recovery?.state === "applied") {
    verification = ["Verification incomplete", "warning"];
    detail = outputs.length ? "Fresh output confirmed from " + outputs.join(", ") + "." : "Waiting for fresh downstream output.";
  } else if (ready) {
    detail = "Approval restores the input and checks for fresh downstream output.";
  } else if (collecting) {
    detail = "Downstream output will be checked after restoration.";
  }
  const progress = verified || outputs.length ? [
    countedEvidence(control.healthy_jobs, "healthy worker", "healthy workers"),
    control.fresh_cycles > 0
      ? countedEvidence(control.fresh_cycles, "fresh cycle per downstream worker", "fresh cycles per downstream worker")
      : countedEvidence(control.healthy_progress, "worker advanced after restoration", "workers advanced after restoration")
  ].filter(Boolean).join(" · ") : "";
  renderResponsePhase("verify", verification, detail, progress);
}

function renderResponse() {
  const control = currentRun?.control;
  const report = control?.kind === "file_input";
  const linux = control?.environment === "linux";
  const simulated = control?.environment === "simulation";
  const environment = byId("response-environment");
  environment.hidden = !linux && !simulated;
  setBadge(environment, linux ? ["Linux guest", "info"] : ["Simulated evidence", "neutral"]);

  let description = "Select a run to see its response evidence.";
  if (report) description = "Linux receipts for the monitor alert, report validation and downstream output.";
  else if (linux) description = "Simulated incident evidence with Linux worker, artifact and recovery receipts.";
  else if (simulated) description = "Actions and outcomes were simulated for this run.";
  else if (currentRun) description = "Response evidence is unavailable for this run.";
  write(byId("response-meta"), description);
  write(byId("investigate-heading"), report ? "Monitor alert" : "Investigate");
  write(byId("contain-heading"), report ? "Diagnose input" : "Contain");
  write(byId("remove-heading"), report ? "Quarantine report" : "Remove artifact");

  const ready = isApprovalReady(currentRun);
  const collecting = isActive(currentRun) || ready;
  byId("response-approval").hidden = !ready;
  const searchProof = byId("verify-search");
  const search = report ? reportSearchProof(control) : "";
  write(searchProof, search);
  searchProof.hidden = !search;
  let pending = ["Pending", "neutral"];
  if (currentRun?.outcome === "normal") pending = ["Normal activity", "neutral"];
  else if (currentRun && !collecting) pending = ["No receipt", "neutral"];

  if (report) {
    renderReportResponse(control, pending, ready, collecting);
    return;
  }

  const evidence = control?.evidence_id;
  const policy = control?.policy_lookup === true;
  let investigation = pending;
  if (evidence) investigation = ["Evidence captured", "success"];
  else if (policy) investigation = ["Policy checked", "info"];
  const policyReceipt = policy ? "Policy lookup recorded." : "";
  const investigationDetail = collecting ? "Waiting for investigation evidence." : "Investigation evidence unavailable.";
  renderResponsePhase("investigate", investigation, evidence ? "Evidence " + evidence : policyReceipt || investigationDetail,
    evidence ? policyReceipt : "");

  const processState = control?.process_state;
  const worker = [control?.process_id, pidLabel(control?.pid)].filter(Boolean).join(" · ");
  const writes = countedEvidence(control?.blocked_writes, "simulated write blocked", "simulated writes blocked");
  let containment = pending;
  if (processState === "exited") containment = ["Worker exited", "success"];
  else if (processState === "paused") containment = ["Worker paused", "warning"];
  else if (control?.blocked_writes > 0) containment = ["Writes blocked", "warning"];
  else if (processState === "running") containment = ["Worker running", "neutral"];
  const containmentDetail = collecting ? "Waiting for a worker receipt." : "Worker receipt unavailable.";
  renderResponsePhase("contain", containment, worker ? "Worker " + worker : containmentDetail, writes);

  const artifact = control?.artifact;
  const artifactId = control?.artifact_id;
  const staged = ready ? countedEvidence(control?.staged_files, "file staged", "files staged") : "";
  let removal = pending;
  if (artifact === "removed") removal = ["Removed", "success"];
  else if (artifact === "quarantined") removal = ["Quarantined", "warning"];
  let artifactDetail = collecting ? "Waiting for an artifact receipt." : "Artifact receipt unavailable.";
  if (artifactId) artifactDetail = "Artifact " + artifactId;
  else if (artifact === "removed") artifactDetail = "Artifact removal recorded.";
  else if (artifact === "quarantined") artifactDetail = "Artifact held in quarantine.";
  const quarantineReceipt = currentRun?.quarantine?.find(entry => entry.id === artifactId);
  const artifactProof = [quarantineReceipt?.verdict === "simulated_indicator_match" ? "Fixture digest matched" : "",
    artifact === "removed" && linux ? "Guest sample absent" : "", staged].filter(Boolean).join(" · ");
  renderResponsePhase("remove", removal, artifactDetail, artifactProof);

  const verified = control?.verified === true;
  let recovery = pending;
  if (linux && linuxControlRegained(control)) recovery = ["Control regained", "success"];
  else if (linux && verified) recovery = ["Verification incomplete", "warning"];
  else if (simulated && verified) recovery = ["Simulation verified", "success"];

  const files = [];
  if (verified) files.push("Files verified");
  if (verified || control?.restored_files > 0) {
    files.push(countedEvidence(control?.restored_files, "file restored", "files restored"));
  }
  if (verified) {
    files.push(countedEvidence(control?.preserved_files, "workspace update preserved", "workspace updates preserved"));
  }
  const progress = [
    countedEvidence(control?.healthy_jobs, "healthy worker", "healthy workers"),
    control?.healthy_progress > 0
      ? countedEvidence(control.healthy_progress, "worker advanced after containment", "workers advanced after containment")
      : ""
  ].filter(Boolean).join(" · ");
  const verificationDetail = collecting ? "Waiting for file verification." : "File verification unavailable.";
  renderResponsePhase("verify", recovery,
    files.filter(Boolean).join(" · ") || verificationDetail, progress);
}

function updateEvent(row, entry) {
  row.dataset.kind = entry.kind;
  write(find(row, ".event-kind"), eventLabels[entry.kind] || entry.kind);
  write(find(row, ".event-tick"), "Tick " + entry.tick);
  write(find(row, ".event-title"), entry.title);
  const detail = find(row, ".event-detail");
  write(detail, entry.detail);
  detail.hidden = !entry.detail;

  const tool = find(row, ".event-tool");
  write(tool, entry.tool);
  tool.hidden = !entry.tool;

  const inspector = find(row, ".event-data");
  inspector.hidden = !entry.data || Object.keys(entry.data).length === 0;
  if (!inspector.hidden) {
    write(find(inspector, "pre"), JSON.stringify(entry.data, null, 2));
  }
}

function renderTimelineFilter() {
  let visibleCount = 0;
  for (const row of timelineList.children) {
    row.hidden = eventFilter.value !== "all" && row.dataset.kind !== eventFilter.value;
    if (!row.hidden) visibleCount += 1;
  }

  const totalCount = timelineList.children.length;
  const counts = visibleCount === totalCount ? String(totalCount) : visibleCount + " of " + totalCount;
  const eventWord = totalCount === 1 ? " event" : " events";
  const tick = currentRun?.tick === undefined ? "" : " · Tick " + currentRun.tick;
  write(byId("timeline-meta"), counts + eventWord + tick);
  timelineList.hidden = visibleCount === 0;
  byId("timeline-empty").hidden = visibleCount > 0;

  if (visibleCount) return;

  const title = byId("timeline-empty-title");
  const detail = byId("timeline-empty-detail");
  if (totalCount) {
    write(title, "No matching events");
    write(detail, "Choose another event type to see recorded activity.");
  } else if (currentRun && !isActive(currentRun)) {
    write(title, "No events recorded");
    write(detail, "");
  } else {
    write(title, currentRun ? "Waiting for activity" : "No activity yet");
    write(detail, "Alerts, evidence and tool results appear here as the run progresses.");
  }
}

function renderTimeline() {
  const entries = [...(currentRun?.timeline ?? [])].sort((first, second) => first.tick - second.tick);
  const previousCount = timelineList.children.length;
  const atLatest = timelineScroll.scrollHeight - timelineScroll.clientHeight - timelineScroll.scrollTop < 28;
  const inspecting = timelineScroll.contains(document.activeElement);
  syncRows(timelineList, entries, "event-template", entry => entry.id, updateEvent);
  renderTimelineFilter();
  if (previousCount && entries.length > previousCount && atLatest && !inspecting) {
    timelineScroll.scrollTop = timelineScroll.scrollHeight;
  }
}

function updateProcess(row, process) {
  write(find(row, ".process-name"), process.name);
  write(find(row, ".process-id"), process.id);
  write(find(row, ".process-pid"), pidLabel(process.pid));
  const identity = find(row, ".process-identity");
  write(identity, process.identity === "approved" ? "Approved" : "Unregistered");
  identity.dataset.tone = process.identity === "approved" ? "neutral" : "warning";
  setBadge(find(row, ".process-state"), workerStates[process.status] || [process.status || "Unknown state", "neutral"]);
  write(find(row, ".write-count"), process.writes);
}

function updateFile(row, file) {
  write(find(row, ".file-path"), file.path);
  write(find(row, ".file-process"), file.last_process ? "Writer " + file.last_process : "");
  setBadge(find(row, ".file-state"), fileStates[file.status] || [file.status, "neutral"]);

  const details = find(row, ".file-hash");
  const hash = file.hash ?? "";
  details.hidden = !hash;
  find(row, ".file-hash-empty").hidden = Boolean(hash);
  write(find(details, "summary code"), hash.length > 9 ? hash.slice(0, 9) + "…" : hash);
  write(find(details, ".full-hash"), hash);
}

function updateQuarantine(row, entry) {
  write(find(row, ".quarantine-path"), entry.path);
  write(find(row, ".quarantine-process"), entry.process_id);
  write(find(row, ".quarantine-verdict"), entry.verdict);
  const control = currentRun?.control;
  const report = control?.kind === "file_input" && control.artifact === "quarantined" && control.artifact_id === entry.id;
  setBadge(find(row, ".quarantine-state"), report ? ["Quarantined", "warning"]
    : entry.removed ? ["Removed", "success"] : entry.blocked ? ["Blocked", "warning"] : ["Observed", "neutral"]);
}

function renderWorkspace() {
  const processes = currentRun?.processes ?? [];
  const files = currentRun?.files ?? [];
  const quarantine = currentRun?.quarantine ?? [];
  const control = currentRun?.control;
  let detail = "Inspect processes, files and quarantined writes.";
  if (control?.kind === "file_input") detail = "Inspect Linux workers, report files and the quarantine receipt.";
  else if (control?.environment === "linux") detail = "Linux process states and simulated workspace file records.";
  else if (control?.environment === "simulation") detail = "Processes and files recorded in the simulation.";
  write(byId("run-environment-detail"), detail);

  const views = [
    ["processes", "process", processes, process => process.id, updateProcess],
    ["files", "file", files, file => file.path, updateFile],
    ["quarantine", "quarantine", quarantine, entry => entry.id, updateQuarantine]
  ];

  for (const [view, type, entries, getKey, update] of views) {
    write(byId("count-" + view), entries.length);
    const table = byId(type + "-table");
    table.hidden = entries.length === 0;
    byId(view + "-empty").hidden = !table.hidden;
    syncRows(byId(type + "-list"), entries, type + "-template", getKey, update);
  }

  write(byId("processes-empty"), currentRun
    ? "No processes recorded."
    : "Process identities and write counts appear after a run starts.");
  write(byId("files-empty"), currentRun
    ? "No files recorded."
    : "The workspace files appear after a run starts.");
}

function selectTab(tab, moveFocus = false) {
  for (const item of tabButtons) {
    const selected = item === tab;
    item.setAttribute("aria-selected", String(selected));
    item.tabIndex = selected ? 0 : -1;
    byId(item.getAttribute("aria-controls")).hidden = !selected;
  }
  if (moveFocus) tab.focus();
}

function updateChange(row, change) {
  write(find(row, ".diff-path"), change.path);
  write(find(row, ".hash-before code"), change.before_hash || "Absent");
  write(find(row, ".hash-after code"), change.after_hash || "Absent");
}

function updatePreserved(row, item) {
  write(find(row, ".diff-path"), item.path);
  write(find(row, ".preserved-hash"), item.hash);
}

function renderRecovery() {
  const recovery = currentRun?.recovery;
  const state = byId("recovery-state");
  const content = byId("recovery-content");
  const empty = byId("recovery-empty");
  content.hidden = !recovery;
  empty.hidden = Boolean(recovery);

  if (!recovery) {
    setBadge(state, ["No plan", "neutral"]);
    write(empty, currentRun?.outcome === "normal"
      ? "No recovery was needed for this run."
      : "A plan appears here when the investigation stages changes for review.");
    return;
  }

  syncRows(byId("change-list"), recovery.changes, "change-template", change => change.path, updateChange);
  syncRows(byId("preserved-list"), recovery.preserved, "preserved-template", item => item.path, updatePreserved);
  byId("change-empty").hidden = recovery.changes.length > 0;
  byId("preserved-section").hidden = recovery.preserved.length === 0;

  const ready = isApprovalReady(currentRun);
  const control = currentRun.control;
  const report = control?.kind === "file_input";
  const linux = control?.environment === "linux";
  const feedback = byId("recovery-feedback");
  const footer = feedback.parentElement;
  applyButton.hidden = !ready;
  applyButton.disabled = applying || opening || starting || injecting;
  const applyLabel = report ? "Restore input and verify" : linux ? "Remove artifact and recover" : "Apply recovery";
  write(applyButton, applying ? "Applying…" : applyLabel);

  footer.dataset.tone = "neutral";
  if (recovery.state === "applied") {
    const verified = report ? reportOutputsVerified(control) : linux ? linuxControlRegained(control) : recovery.verified;
    setBadge(state, verified ? ["Verified", "success"] : ["Applied", "warning"]);
    footer.dataset.tone = verified ? "success" : "warning";
    const confirmation = report && verified
      ? "Input restored and " + countedEvidence(control.restored_outputs.length, "downstream output verified", "downstream outputs verified") + "."
      : "Recovery verified against the staged plan.";
    write(feedback, verified ? confirmation : "Recovery was applied. Verification is pending.");
  } else {
    setBadge(state, ["Staged", "warning"]);
    if (recoveryError) footer.dataset.tone = "danger";
    let instructions = "Approval is unavailable for this run.";
    if (ready) {
      if (report) instructions = "Review the input to restore before verifying downstream outputs.";
      else if (linux) instructions = "Review the files to restore before approving artifact removal.";
      else instructions = "Review and approve the listed changes.";
    }
    write(feedback, recoveryError || instructions);
  }
}

function updateHistoryRow(row, run) {
  const label = caseLabel(run.case);
  write(find(row, ".history-case strong"), label);
  const time = find(row, "time");
  const date = new Date(run.created_at);
  if (Number.isFinite(date.getTime())) {
    time.dateTime = date.toISOString();
    write(time, dateFormat.format(date));
  } else {
    time.removeAttribute("datetime");
    write(time, run.created_at);
  }
  write(find(row, ".history-summary"), run.summary);
  write(find(row, ".history-mode"), modeLabel(run.mode));
  const status = runStates[run.status] || ["Unknown state", "neutral"];
  setBadge(find(row, ".history-state"), run.status === "completed" && outcomeLabels[run.outcome]
    ? [outcomeLabels[run.outcome], status[1]]
    : status);
}

function renderHistory() {
  syncRows(historyList, history, "history-template", run => run.id, updateHistoryRow);
  historyList.hidden = history.length === 0;
  const empty = byId("history-empty");
  empty.hidden = !historyList.hidden || Boolean(historyError);
  write(empty, historyMessage);
  const error = byId("history-error");
  error.hidden = !historyError;
  write(error, historyError);

  for (const [index, run] of history.entries()) {
    const row = historyList.children[index];
    const button = find(row, ".history-open");
    const selected = currentRun?.id === run.id;
    const label = caseLabel(run.case);
    write(find(row, ".history-case strong"), label);
    row.dataset.current = String(selected);
    const action = selected ? "Go to timeline" : "View run";
    write(button, action);
    button.setAttribute("aria-label", action + " for " + label
      + " (" + find(row, "time").textContent + ")");
    if (selected) {
      button.setAttribute("aria-current", "true");
    } else {
      button.removeAttribute("aria-current");
    }
  }
}

async function refreshHistory() {
  const revision = ++historyRevision;
  try {
    const response = await requestJson("/api/runs");
    if (revision !== historyRevision) return;
    history = response.runs;
    historyMessage = "No runs yet.";
    historyError = "";
  } catch (error) {
    if (revision !== historyRevision) return;
    historyError = errorMessage("Could not load recent runs.", error);
  }
  renderHistory();
}

function setRun(run) {
  if (currentRun?.id !== run.id) {
    eventFilter.value = "all";
    recoveryError = "";
    for (const id of ["timeline-list", "process-list", "file-list", "quarantine-list", "change-list", "preserved-list"]) {
      byId(id).replaceChildren();
    }
    timelineScroll.scrollTop = 0;
  }
  currentRun = run;
  renderActions();
  renderSession();
  renderResponse();
  renderTimeline();
  renderWorkspace();
  renderRecovery();
  renderHistory();
}

function stopPolling() {
  pollRevision += 1;
  clearTimeout(pollTimer);
}

function schedulePoll(delay = 650) {
  clearTimeout(pollTimer);
  if (!shouldPollRun(currentRun)) return;
  const id = currentRun.id;
  const revision = pollRevision;
  pollTimer = setTimeout(() => pollRun(id, revision), delay);
}

function shouldPollRun(run) {
  return isActive(run) || (run?.control?.environment === "linux" && isApprovalReady(run));
}

async function pollRun(id, revision) {
  try {
    const run = await requestJson(runPath(id));
    if (revision !== pollRevision) return;
    clearNotice("poll");
    const approveFocused = document.activeElement === applyButton || document.activeElement === byId("response-approval");
    setRun(run);
    if (approveFocused && !isApprovalReady(run)) byId("recovery-heading").focus();
    if (shouldPollRun(run)) {
      schedulePoll();
    } else {
      void refreshHistory();
    }
  } catch (error) {
    if (revision !== pollRevision) return;
    showNotice(errorMessage("Run updates paused. Reconnecting automatically.", error), "poll");
    schedulePoll(2200);
  }
}

async function startRun(event) {
  event.preventDefault();
  if (startButton.disabled) return;

  const settings = { case: caseSelect.value, mode: modeSelect.value };
  if (seedInput.value !== "") {
    const seed = seedInput.valueAsNumber;
    if (!Number.isInteger(seed) || seed < Number(seedInput.min) || seed > Number(seedInput.max)) {
      showNotice(seedRangeMessage, "seed");
      seedInput.focus();
      return;
    }
    settings.seed = seed;
  }

  starting = true;
  stopPolling();
  clearNotice();
  renderActions();
  renderRecovery();
  try {
    setRun(await requestJson("/api/runs", settings));
    void refreshHistory();
  } catch (error) {
    showNotice(errorMessage("Could not start the run.", error), "start");
  } finally {
    starting = false;
    renderActions();
    renderRecovery();
    schedulePoll();
  }
}

async function openRun(id, headingId = "timeline-heading", refresh = false) {
  if (starting || applying || opening || injecting) return;
  const heading = byId(headingId);
  if (currentRun?.id === id && !refresh) {
    heading.focus();
    return;
  }

  opening = true;
  stopPolling();
  renderActions();
  renderRecovery();
  showNotice("Opening run…", "history", "info");
  try {
    setRun(await requestJson(runPath(id)));
    clearNotice("history");
    heading.focus();
  } catch (error) {
    showNotice(errorMessage("Could not open the run.", error), "history");
    byId("run-notice").scrollIntoView({ block: "nearest" });
  } finally {
    opening = false;
    renderActions();
    renderRecovery();
    schedulePoll();
  }
}

async function applyRecovery() {
  if (!isApprovalReady(currentRun) || applyButton.disabled) return;
  const run = currentRun;
  const wasFocused = document.activeElement === applyButton;
  applying = true;
  stopPolling();
  recoveryError = "";
  renderActions();
  renderRecovery();

  try {
    setRun(await requestJson(runPath(run.id) + "/apply", { recovery_id: run.recovery.id }));
    void refreshHistory();
  } catch (error) {
    recoveryError = errorMessage("Could not confirm recovery.", error);
    try {
      const updated = await requestJson(runPath(run.id));
      if (updated.recovery?.state === "applied") recoveryError = "";
      setRun(updated);
      void refreshHistory();
    } catch {
      // Keep the last confirmed view available for review and retry.
    }
  } finally {
    applying = false;
    renderActions();
    renderRecovery();
    schedulePoll();
    if (liveCaseNames.has(run.case)) restartLivePoll();
    if (wasFocused && (document.activeElement === document.body || document.activeElement === applyButton)) {
      if (applyButton.hidden || !isApprovalReady(currentRun)) {
        byId("recovery-heading").focus();
      } else {
        applyButton.focus();
      }
    }
  }
}

runForm.addEventListener("submit", startRun);
modeSelect.addEventListener("change", () => { liveMode.value = modeSelect.value; });
liveMode.addEventListener("change", () => { modeSelect.value = liveMode.value; });
for (const button of livePresetButtons) {
  button.addEventListener("click", () => {
    void injectIncident({ ...sampleProfile, kind: button.dataset.kind });
  });
}
liveProfileInput.addEventListener("change", loadIncidentProfile);
byId("live-profile-form").addEventListener("submit", event => {
  event.preventDefault();
  void injectIncident(uploadedProfile);
});
byId("profile-sample").href = "data:application/json;charset=utf-8," + encodeURIComponent(JSON.stringify(sampleProfile, null, 2) + "\n");
liveOpenButton.addEventListener("click", () => {
  const id = liveWorkspace?.active_run_id || liveWorkspace?.last_run_id;
  const heading = liveWorkspace?.active_status === "waiting_approval" ? "recovery-heading" : "timeline-heading";
  if (id) void openRun(id, heading, true);
});
seedInput.addEventListener("invalid", () => showNotice(seedRangeMessage, "seed"));
seedInput.addEventListener("input", () => {
  if (seedInput.validity.valid) clearNotice("seed");
});
byId("retry-button").addEventListener("click", () => {
  void loadConfig();
  void refreshHistory();
});
applyButton.addEventListener("click", applyRecovery);
eventFilter.addEventListener("change", renderTimelineFilter);

tabList.addEventListener("click", event => {
  const tab = event.target.closest('[role="tab"]');
  if (tab) selectTab(tab);
});

tabList.addEventListener("keydown", event => {
  const index = tabButtons.indexOf(document.activeElement);
  if (index < 0) return;
  let next;
  switch (event.key) {
    case "ArrowLeft": next = (index + tabButtons.length - 1) % tabButtons.length; break;
    case "ArrowRight": next = (index + 1) % tabButtons.length; break;
    case "Home": next = 0; break;
    case "End": next = tabButtons.length - 1; break;
    default: return;
  }
  event.preventDefault();
  selectTab(tabButtons[next], true);
});

historyList.addEventListener("click", event => {
  const button = event.target.closest(".history-open");
  if (button) void openRun(button.closest(".history-row").dataset.recordKey);
});

renderActions();
void loadConfig();
void refreshHistory();
restartLivePoll();
