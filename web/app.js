"use strict";

const byId = id => document.getElementById(id);
const find = (root, selector) => root.querySelector(selector);
const applyButton = byId("apply-button");
const eventFilter = byId("event-filter");
const timelineList = byId("timeline-list");
const timelineScroll = byId("timeline-scroll");
const historyList = byId("history-list");
const tabList = byId("workspace-tabs");
const tabButtons = Array.from(tabList.querySelectorAll('[role="tab"]'));
const liveMode = byId("live-mode");
const liveTestButtons = Array.from(document.querySelectorAll(".live-controls button[data-kind]"));
const liveOpenButton = byId("live-open");
const blindReportKind = "report_blind";
const liveCaseNames = new Map([
  ["live_changes", "Live file changes"],
  ["live_missing", "Live missing files"],
  ["live_unattributed", "Live unattributed changes"],
  ["live_report_missing_field", "Missing report field"],
  ["live_report_wrong_type", "Wrong field type"],
  ["live_report_stale", "Stale report version"],
  ["live_report_blind", "Blind report test"],
  ["live_report_normal", "Valid report update"],
  ["live_report_integrity", "Independent report input faults"],
  ["live_report_outage", "Report endpoint outage"]
]);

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
let opening = false;
let applying = false;
let noticeSource = "";
let recoveryError = "";
let liveWorkspace = null;
let liveConnection = "connecting";
let livePollRevision = 0;
let livePollTimer;
let injecting = false;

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
  liveMode.disabled = !config;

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
    config = response;
    liveMode.querySelector('option[value="live"]').disabled = !config.llm_available;
    liveMode.value = config.llm_available ? config.default_mode : "demo";

    const engine = byId("engine-state");
    engine.dataset.tone = config.llm_available ? "success" : "neutral";
    engine.title = config.llm_available ? config.model : "Scripted reference runs are available.";
    write(byId("engine-label"), config.llm_available ? "Live model configured" : "Scripted reference only");
    clearNotice("config");
  } catch (error) {
    byId("engine-state").dataset.tone = "danger";
    write(byId("engine-label"), "Server unavailable");
    showNotice(errorMessage("Could not load report test controls.", error), "config");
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

function reportRestriction(requirePipeline = false) {
  if (liveConnection === "connecting") return "Checking the Linux guest connection…";
  if (liveConnection === "disconnected") return "Reconnect to the workspace to run report tests.";
  if (!liveWorkspace?.guest?.configured) return "Report tests require a configured Linux guest.";
  if (!liveWorkspace.guest.online) return "Reconnect the Linux guest to run report tests.";
  const jobs = liveWorkspace.jobs ?? [];
  if (requirePipeline && !reportPipeline.every(name => jobs.some(job => job.name === name))) {
    return "Wait for the Linux report workers to connect.";
  }
  if (!activeLiveStates.has(liveWorkspace.active_status) && !isActive(currentRun)
      && jobs.some(job => job.name === "Report Source")
      && jobs.some(job => job.status !== "running" || job.output_state !== "healthy")) {
    return "Wait for the Linux workers to report healthy output.";
  }
  return "";
}

function canInject(kind) {
  const blind = kind === blindReportKind;
  return Boolean(config) && !reportRestriction(blind)
    && !activeLiveStates.has(liveWorkspace?.active_status)
    && !(blind && isApprovalReady(currentRun))
    && !opening && !applying && !injecting && !isActive(currentRun);
}

function renderLiveActions() {
  for (const button of liveTestButtons) {
    button.setAttribute("aria-disabled", String(!canInject(button.dataset.kind)));
  }

  const waiting = liveWorkspace?.active_status === "waiting_approval";
  const active = liveWorkspace?.active_run_id;
  const recent = liveWorkspace?.last_run_id;
  const moveFocus = !active && !recent && document.activeElement === liveOpenButton;
  liveOpenButton.hidden = !active && !recent;
  if (moveFocus) (liveMode.disabled ? byId("live-heading") : liveMode).focus();
  write(liveOpenButton, waiting ? "Review recovery" : active ? "View live incident" : "View last live incident");
  liveOpenButton.setAttribute("aria-disabled", String(opening || applying || injecting));

  const restriction = reportRestriction(true);
  let status = ["Connecting", "neutral"];
  let detail = "";
  if (liveConnection === "disconnected") {
    status = ["Disconnected", "danger"];
    detail = liveWorkspace
      ? "Showing the last scheduler update. Reconnecting automatically."
      : "Reconnecting to the scheduler automatically.";
  } else if (liveWorkspace?.guest?.configured && !liveWorkspace.guest.online) {
    status = ["Guest offline", "danger"];
    detail = "A connected Linux guest is required to run report tests.";
  } else if (injecting) {
    status = ["Injecting", "info"];
  } else if (applying) {
    status = ["Applying recovery", "info"];
  } else if (opening) {
    status = ["Opening run", "info"];
  } else if (waiting) {
    status = ["Awaiting approval", "warning"];
    detail = "Review the staged recovery before starting another test.";
  } else if (liveWorkspace?.active_status === "queued" || liveWorkspace?.active_status === "investigating") {
    status = runStates[liveWorkspace.active_status];
    detail = "A live incident is in progress.";
  } else if (isActive(currentRun)) {
    status = ["Run in progress", "info"];
  } else if (liveConnection === "connected") {
    if (!liveWorkspace?.guest?.configured) status = ["Guest required", "warning"];
    else if (restriction) status = ["Workers warming up", "info"];
    else if (config) status = ["Ready", "success"];
    else {
      status = ["Connected", "info"];
      detail = configuring ? "Loading test controls…" : "Retry the connection in Activity timeline to enable report tests.";
    }
  }
  setBadge(byId("live-state"), status);
  write(byId("live-state-detail"), detail);
  const help = byId("live-report-help");
  const reason = isApprovalReady(currentRun) ? "Review the staged recovery before running a blind test." : detail || status[0];
  const message = canInject(blindReportKind) ? "" : restriction || reason;
  write(help, message);
  help.hidden = !message;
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

function showLiveFeedback(message, tone = "info") {
  const feedback = byId("live-feedback");
  feedback.dataset.tone = tone;
  write(feedback, message);
}

async function injectIncident(kind) {
  if (!canInject(kind)) return;

  const blind = kind === blindReportKind;
  injecting = true;
  stopPolling();
  clearNotice();
  showLiveFeedback("");
  renderActions();
  renderRecovery();
  try {
    const run = await requestJson("/api/live/inject", { kind, target: "mixed", intensity: 6, mode: liveMode.value });
    liveWorkspace.active_run_id = run.id;
    liveWorkspace.active_status = run.status;
    liveWorkspace.last_run_id = run.id;
    setRun(run);
    showLiveFeedback(blind ? "Blind test started." : "Report test started.");
    void refreshHistory();
  } catch (error) {
    const message = blind ? "Could not start the blind test." : "Could not start the report test.";
    showLiveFeedback(errorMessage(message, error), "danger");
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
    const environment = currentRun.control?.environment;
    if (environment === "linux") parts.push("Linux guest");
    else if (environment === "simulation") parts.push("Simulated evidence");
    if (currentRun.mode === "live" && currentRun.model) parts.push(currentRun.model);
    if (!currentRun.blind && currentRun.seed !== null && currentRun.seed !== undefined) parts.push("Seed " + currentRun.seed);
    if (outcomeLabels[currentRun.outcome]) parts.push(outcomeLabels[currentRun.outcome]);
    const blind = currentRun.blind;
    if (typeof blind?.passed === "boolean") {
      parts.push(blind.passed ? "Blind test passed" : "Blind test failed", caseLabel(currentRun.resolved_case));
      const paths = blind.expected_paths ?? (blind.expected_path ? [blind.expected_path] : []);
      if (paths.length) {
        parts.push((paths.length === 1 ? "Expected root path " : "Expected root paths ") + paths.join(", "));
      } else if (blind.expected_action === "restore_service") {
        parts.push("Expected recovery to restore the " + (currentRun.recovery?.service || "/report") + " endpoint");
      } else {
        parts.push(blind.passed ? "No report fault found" : "Expected a fault-free report update");
      }
    }

    write(metadata, parts.join(" · "));
    write(summary, currentRun.summary);
    summary.hidden = !currentRun.summary;
  } else {
    setBadge(state, ["No run selected", "neutral"]);
    write(metadata, "");
    write(summary, "");
    summary.hidden = true;
  }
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
  return control.verified === true && required.every(name => outputs.includes(name))
    && (!control.service_issue || control.service_restored === true);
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
    write(detail, currentRun ? "" : "Run a report test or open a previous run.");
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
  const report = control?.kind === "file_input" && control.artifact === "quarantined";
  setBadge(find(row, ".quarantine-state"), report ? ["Quarantined", "warning"]
    : entry.removed ? ["Removed", "success"] : entry.blocked ? ["Blocked", "warning"] : ["Observed", "neutral"]);
}

function renderWorkspace() {
  const files = currentRun?.files ?? [];
  const quarantine = currentRun?.quarantine ?? [];
  const views = [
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

  write(byId("files-empty"), currentRun
    ? "No files recorded."
    : "No run selected.");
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

function renderRecoveryVerification(control, applied) {
  let outputs = "";
  let progress = "";
  let search = "";
  if (applied && control?.kind === "file_input") {
    const restored = control.restored_outputs ?? [];
    if (restored.length) {
      outputs = "Fresh output confirmed from " + restored.join(", ") + ".";
      progress = [
        countedEvidence(control.healthy_jobs, "healthy worker", "healthy workers"),
        control.fresh_cycles > 0
          ? countedEvidence(control.fresh_cycles, "fresh cycle per downstream worker", "fresh cycles per downstream worker")
          : countedEvidence(control.healthy_progress, "worker advanced after restoration", "workers advanced after restoration")
      ].filter(Boolean).join(" · ");
    }
    search = reportSearchProof(control);
  } else if (applied && control) {
    const verified = control.verified === true;
    outputs = [
      verified ? "Files verified" : "",
      verified || control.restored_files > 0 ? countedEvidence(control.restored_files, "file restored", "files restored") : "",
      verified ? countedEvidence(control.preserved_files, "workspace update preserved", "workspace updates preserved") : ""
    ].filter(Boolean).join(" · ");
    progress = [
      countedEvidence(control.healthy_jobs, "healthy worker", "healthy workers"),
      control.healthy_progress > 0
        ? countedEvidence(control.healthy_progress, "worker advanced after containment", "workers advanced after containment") : ""
    ].filter(Boolean).join(" · ");
  }

  const entries = [["verified-outputs", outputs], ["verified-progress", progress], ["verified-search", search]];
  for (const [id, text] of entries) {
    const item = byId(id);
    write(item, text);
    item.hidden = !text;
  }
  byId("verification-section").hidden = !(outputs || progress || search);
}

function renderRecovery() {
  const recovery = currentRun?.recovery;
  const state = byId("recovery-state");
  const content = byId("recovery-content");
  const empty = byId("recovery-empty");
  content.hidden = !recovery;
  empty.hidden = Boolean(recovery);
  state.closest(".recovery-panel").dataset.staged = String(isApprovalReady(currentRun));
  renderRecoveryVerification(currentRun?.control, recovery?.state === "applied");

  if (!recovery) {
    setBadge(state, ["No plan", "neutral"]);
    write(empty, currentRun?.outcome === "normal"
      ? "No recovery was needed for this run."
      : "No recovery is staged.");
    return;
  }

  const service = recovery.service;
  const changeList = byId("change-list");
  syncRows(changeList, recovery.changes, "change-template", change => change.path, updateChange);
  syncRows(byId("preserved-list"), recovery.preserved, "preserved-template", item => item.path, updatePreserved);
  write(byId("change-heading"), service ? "Service endpoint" : "Restore");
  changeList.hidden = Boolean(service) || recovery.changes.length === 0;
  byId("service-plan").hidden = !service;
  write(byId("service-endpoint"), service);
  byId("change-empty").hidden = Boolean(service) || recovery.changes.length > 0;
  byId("preserved-section").hidden = recovery.preserved.length === 0;

  const ready = isApprovalReady(currentRun);
  const control = currentRun.control;
  const report = control?.kind === "file_input";
  const linux = control?.environment === "linux";
  const feedback = byId("recovery-feedback");
  const footer = feedback.parentElement;
  applyButton.hidden = !ready;
  applyButton.disabled = applying || opening || injecting;
  const applyLabel = service ? "Restore service and verify"
    : report ? (recovery.changes.length > 1 ? "Restore inputs and verify" : "Restore input and verify")
      : linux ? "Remove artifact and recover" : "Apply recovery";
  write(applyButton, applying ? "Applying…" : applyLabel);

  footer.dataset.tone = "neutral";
  if (recovery.state === "applied") {
    const verified = report ? reportOutputsVerified(control) : linux ? linuxControlRegained(control) : recovery.verified;
    setBadge(state, verified ? ["Verified", "success"] : ["Applied", "warning"]);
    footer.dataset.tone = verified ? "success" : "warning";
    let confirmation = "Recovery verified against the staged plan.";
    if (report && verified) {
      const restored = service ? "The " + service + " endpoint was restored"
        : recovery.changes.length > 1 ? "Inputs restored" : "Input restored";
      confirmation = restored + " and "
        + countedEvidence(control.restored_outputs.length, "downstream output verified", "downstream outputs verified") + ".";
    }
    const pending = service ? "Verification of the " + service + " endpoint is pending."
      : "Recovery was applied. Verification is pending.";
    write(feedback, verified ? confirmation : pending);
  } else {
    setBadge(state, ["Staged", "warning"]);
    if (recoveryError) footer.dataset.tone = "danger";
    let instructions = "Approval is unavailable for this run.";
    if (ready) {
      if (service) instructions = "Review the " + service + " endpoint before approving service restoration.";
      else if (report) instructions = recovery.changes.length > 1
        ? "Review the inputs to restore before verifying downstream outputs."
        : "Review the input to restore before verifying downstream outputs.";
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
    for (const id of ["timeline-list", "file-list", "quarantine-list", "change-list", "preserved-list"]) {
      byId(id).replaceChildren();
    }
    timelineScroll.scrollTop = 0;
  }
  currentRun = run;
  renderActions();
  renderSession();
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
    const approveFocused = document.activeElement === applyButton;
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

async function openRun(id, headingId = "timeline-heading", refresh = false) {
  if (applying || opening || injecting) return;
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

for (const button of liveTestButtons) {
  button.addEventListener("click", () => {
    void injectIncident(button.dataset.kind);
  });
}
liveOpenButton.addEventListener("click", () => {
  const id = liveWorkspace?.active_run_id || liveWorkspace?.last_run_id;
  const heading = liveWorkspace?.active_status === "waiting_approval" ? "recovery-heading" : "timeline-heading";
  if (id) void openRun(id, heading, true);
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
