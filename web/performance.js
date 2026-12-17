"use strict";

const el = id => document.getElementById(id);
const node = (tag, content, cls) => {
  const n = document.createElement(tag);
  if (content !== undefined) n.textContent = content;
  if (cls) n.className = cls;
  return n;
};
const set = (id, content) => { if (el(id).textContent !== content) el(id).textContent = content; };
const statuses = {
  starting: "Starting", measuring: "Measuring", diagnosing: "Diagnosing", testing: "Testing",
  verifying: "Verifying", monitoring: "Monitoring", watching: "Watching only", switching: "Switching load",
  completed: "Verified", needs_review: "Needs review", failed: "Failed", stopped: "Stopped", interrupted: "Interrupted"
};
const kinds = {
  decision: ["Decision", "warning"], evidence: ["Evidence", "info"], tool: ["MCP tool", "neutral"],
  web: ["Web docs", "info"], rag: ["Runbook", "info"], control: ["Harness", "neutral"],
  verified: ["Verified", "success"], rollback: ["Rollback", "danger"]
};
const metricDefs = [
  ["peak_mib", "Peak RAM", "MiB", "max_mib", "memory"],
  ["p95_ms", "p95 latency", "ms", "max_p95_ms", "latency"],
  ["rps", "Throughput", "correct/s", "min_rps", "throughput"],
  ["queued", "Waiting", "requests", "max_queued", "queue"]
];
const gameMetrics = [
  ["fps", "Frame rate", "FPS", "min_fps", "fps"],
  ["cpu", "Game CPU", "%", "max_cpu", "cpu"],
  ["peak_mib", "Game RAM", "MiB", "max_mib", "memory"]
];
const linuxMetrics = [
  ["cpu", "Scope CPU", "%", "max_cpu", "cpu"],
  ["peak_mib", "Scope RAM", "MiB", "max_mib", "memory"],
  ["read_mib_s", "Input rate", "MiB/s", "min_read", "input"]
];
const minimum = key => ["fps", "rps", "read_mib_s", "ssim"].includes(key);
const isEncoding = task => task?.request.workload === "encoding";
const encodingMetrics = [
  ["fps", "Encode speed", "FPS", "min_fps", "fps"],
  ["cpu", "Encoder CPU", "%", "max_cpu", "cpu"],
  ["peak_mib", "Peak memory", "MiB", "max_mib", "memory"],
  ["ssim", "Similarity", "SSIM", "min_ssim", "quality"]
];
const encodingLabel = c => c.preset + " · " + (c.threads === 1 ? "1 thread" : (c.threads || "auto") + " threads") + " · CRF " + c.crf +
  " · CPU " + (c.cpu ? c.cpu + "%" : "unlimited") + " · weight " + c.weight;
const isLinux = task => task?.request.workload === "linux";
const linuxLabel = c => "CPU quota " + (c.quota ? c.quota + "%" : "unlimited") + " · weight " + c.weight +
  " · MemoryHigh " + (c.high ? c.high + " MiB" : "off");
const reading = (v, unit = "%") => v == null ? "Unavailable" : v + unit;
function linuxDetail(m) {
  const cores = Object.entries(m.cores).map(([k,v]) => k + " " + v + "%").join("  /  ");
  const stalls = Object.entries(m.pressure).map(([k,v]) => k + " " + reading(v)).join(" · ");
  return [cores, "Stalls · " + stalls, "GPU " + reading(m.gpu), "Available " + m.available + " MiB"].join("  •  ");
}
let discoveryStarted = false, scanning = false, inspecting = false;
async function inspectApp() {
  const key = el("apps").value;
  if (!key || inspecting || el("discovery").hidden || document.hidden) return;
  inspecting = true;
  try {
    const result = await request("/api/linux/apps/" + key);
    if (el("apps").value !== key) return;
    const m = result.sample;
    if (!m) {
      set("app-diagnosis", "Measuring a new window…");
      return;
    }
    const metrics = [["CPU", reading(m.cpu)], ["Busiest thread", reading(m.hot_thread)],
      ["RSS", reading(m.peak_mib, " MiB")], ["Disk read", reading(m.disk_read, " MiB/s")],
      ["Disk write", reading(m.disk_write, " MiB/s")]];
    el("app-metrics").replaceChildren(...metrics.map(([label,value]) => {
      const strong = node("strong", value);
      strong.prepend(node("small", label));
      return strong;
    }));
    set("app-diagnosis", m.signals.join(" "));
    set("app-detail", linuxDetail(m));
  } catch {
    if (el("apps").value === key) {
      set("app-metrics", "");
      set("app-detail", "");
      set("app-diagnosis", "Process unavailable. Refresh the list.");
    }
  } finally { inspecting = false; }
}
async function scan() {
  if (scanning) return;
  scanning = discoveryStarted = true;
  el("rescan").disabled = true;
  try {
    const info = await request("/api/linux/apps");
    set("capacity", info.apps.length + " processes · " + info.cpus + " logical CPUs · " +
      (info.managed ? "CPU and memory controls · I/O weight " + (info.io ? "supported" : "unavailable") :
       "Read only. Check systemd user scope support."));
    const before = el("apps").value;
    el("apps").replaceChildren(...info.apps.map(a => new Option(a.name + " · PID " + a.pid + " · " +
      a.rss + " MiB · " + count(a.threads,"thread"), a.key)));
    if (info.apps.some(a => a.key === before)) el("apps").value = before;
    if (!selected && !latest?.active) {
      const target = el("linux-target"), previous = target.value;
      const names = {gzip: "gzip · Compression", sha256sum: "SHA-256 · Hashing"};
      const choices = info.demos.map(d => new Option(names[d], d));
      if (info.managed) for (const a of info.apps.filter(a => a.scope)) {
        choices.push(new Option(a.scope + " · PID " + a.pid, a.key));
      }
      target.replaceChildren(...(choices.length ? choices : [new Option("No managed workloads", "")]));
      if (choices.some(c => c.value === previous)) target.value = previous;
      controls();
    }
    el("apps").onchange();
  } catch (e) {
    set("capacity", e.message);
  } finally {
    scanning = false;
    el("rescan").disabled = false;
  }
}
el("rescan").onclick = scan;
el("apps").onchange = () => {
  set("app-metrics", "");
  set("app-detail", "");
  set("app-diagnosis", "Measuring a new window…");
  inspectApp();
};
setInterval(inspectApp, 2200);
const isGame = task => task?.request.workload === "game";
const isLinuxGame = task => isGame(task) && task.request.host === "linux";
function graphics(c) {
  const os = c.cpu_limit === undefined ? "" : " · quota " + (c.cpu_limit ? c.cpu_limit + "%" : "off") +
    " · weight " + c.weight + " · MemoryHigh " + (c.high ? c.high + " MiB" : "off");
  return c.scale + "% scale · " + (c.shadows ? "shadows on" : "shadows off") +
    " · MSAA " + ["off", "2×", "4×"][c.aa] + " · " + c.cap + " FPS cap" + os;
}
let enabled = false, busy = false, version = 0, source = "", selected = "", latest = null, shown = null;
let historyKey = "", logKey = "", docKey = "", formKey = "";
let draft = null;
const count = (n, text) => n + " " + text + (n === 1 ? "" : "s");
const endpoint = "/api/performance";

async function request(path, body) {
  const res = await fetch(path, body === undefined ? {cache: "no-store"} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
  });
  const value = await res.json();
  if (!res.ok) throw new Error(typeof value.detail === "string" ? value.detail : "Check the task settings.");
  return value;
}

function error(message = "") {
  el("error").hidden = !message;
  set("error", message);
}
function form() {
  if (el("workload").value === "encoding") {
    const profile = el("encoding-profile").value;
    return {workload: "encoding", mode: el("mode").value, profile, web: el("web").checked,
      monitor: profile !== "benchmark" && el("duration").value === "monitor", max_mib: 1024,
      min_fps: Number(el("encoding-fps").value), max_cpu: Number(el("encoding-cpu").value),
      min_ssim: Number(el("encoding-ssim").value), max_trials: Number(el("budget").value)};
  }
  if (el("workload").value === "linux") {
    return {workload: "linux", mode: el("mode").value, monitor: el("duration").value === "monitor",
            target: el("linux-target").value, web: el("web").checked, max_mib: Number(el("linux-ram").value),
            min_read: Number(el("linux-read").value), max_cpu: Number(el("linux-cpu").value),
            max_trials: Number(el("budget").value)};
  }
  if (el("workload").value.startsWith("game")) {
    return {workload: "game", host: el("workload").value === "game-linux" ? "linux" : "windows",
            mode: el("mode").value, monitor: el("duration").value === "monitor",
            profile: el("graphics").value, web: el("web").checked, max_mib: Number(el("game-memory").value),
            min_fps: Number(el("fps").value), max_cpu: Number(el("cpu").value), max_trials: Number(el("budget").value)};
  }
  return {mode: el("mode").value, monitor: el("duration").value === "monitor", profile: el("profile").value,
          rate: Number(el("rate").value), web: el("web").checked, max_mib: Number(el("memory").value),
          max_p95_ms: Number(el("latency").value), max_trials: Number(el("budget").value)};
}
let linuxSetup = null, checkingLinux = false;
async function checkLinuxGame() {
  if (checkingLinux) return;
  checkingLinux = true;
  try {
    const result = await request("/api/linux/game");
    linuxSetup = result.ready;
    set("game-ready", result.ready ? "Linux setup detected" : "Missing " +
      Object.keys(result.checks).filter(k => !result.checks[k]).join(", "));
  } catch (e) {
    linuxSetup = false;
    set("game-ready", e.message);
  } finally {
    checkingLinux = false;
    controls();
  }
}
function controls() {
  const running = !!latest?.active;
  const locked = !!selected || running;
  const key = locked ? shown?.id : "";
  if (selected && !draft) draft = form();
  if ((key && formKey !== key) || (!locked && draft)) {
    const r = locked ? shown.request : draft;
    if (!selected) draft = null;
    el("mode").value = r.mode;
    el("duration").value = r.monitor ? "monitor" : "once";
    el("workload").value = r.host === "linux" ? "game-linux" : r.workload || "search";
    if (r.workload === "encoding") {
      el("encoding-profile").value = r.profile;
      el("encoding-fps").value = r.min_fps;
      el("encoding-cpu").value = r.max_cpu;
      el("encoding-ssim").value = r.min_ssim;
    } else if (r.workload === "linux") {
      const target = el("linux-target");
      if (![...target.options].some(o => o.value === r.target))
        target.add(new Option(shown.platform || r.target, r.target));
      target.value = r.target;
      el("linux-cpu").value = r.max_cpu;
      el("linux-ram").value = r.max_mib;
      el("linux-read").value = r.min_read;
    } else if (r.workload === "game") {
      el("graphics").value = r.profile;
      el("fps").value = r.min_fps;
      el("cpu").value = r.max_cpu;
      el("game-memory").value = r.max_mib;
    } else {
      el("profile").value = r.profile;
      el("rate").value = r.rate;
      el("memory").value = r.max_mib;
      el("latency").value = r.max_p95_ms;
    }
    el("budget").value = r.max_trials;
    el("web").checked = r.web;
  }
  formKey = key;
  set("form-title", selected ? "Saved settings" : running || !latest ? "Task settings" : "Next task");
  const r = form();
  const game = r.workload === "game";
  el("game-linux-help").hidden = r.host !== "linux";
  if (r.host === "linux" && linuxSetup === null) checkLinuxGame();
  const linux = r.workload === "linux";
  el("discovery").hidden = !linux;
  if (linux && !discoveryStarted) scan();
  const encoding = r.workload === "encoding";
  const benchmark = encoding && r.profile === "benchmark";
  el("duration").closest("label").hidden = benchmark;
  for (const id of ["search-settings", "search-limits", "game-settings", "linux-settings", "encoding-settings"]) {
    const group = el(id);
    group.hidden = !id.startsWith(r.workload || "search");
    group.querySelectorAll("input,select").forEach(input => input.disabled = group.hidden);
  }
  set("scope", benchmark ? "Ten scored clips. Segments 4–7 add two CPU workers. Failed clips trigger short tuning checks. Up to eight live calls." :
    encoding ? "Each check encodes the staged video in a temporary Linux scope. Two fresh passes verify the settings." :
    linux ? "Only the selected scope changes. Demo workers read a generated stream and discard output." :
    game ? "Keep the game visible. F8 toggles mouse capture. Stop closes the game." :
    "Only the isolated search replica changes.");
  el("fields").disabled = busy || !enabled || locked;
  el("start").hidden = running && !selected;
  el("start").disabled = busy || !enabled || (!selected && ((linux && !r.target) ||
    (r.host === "linux" && !linuxSetup)));
  set("start", selected ? "Return to latest task" : linux ? (r.monitor ? "Tune & monitor" : "Run Linux trial") :
    game ? (r.monitor ? "Launch & monitor TPS" : "Run TPS trial") :
    r.monitor ? "Start monitoring" : "Start task");
  if (!selected && encoding) set("start", benchmark ? "Run full benchmark" : "Tune FFmpeg");
  el("switch").hidden = !!selected || !running || !latest.request.monitor || isGame(latest) || isLinux(latest) || isEncoding(latest);
  el("switch").disabled = busy || !["monitoring", "watching"].includes(latest?.status);
  set("switch", "Switch to " + (latest?.goal.rate === 20 ? 60 : 20) + " req/s");
  el("stop").hidden = !!selected || !running;
  el("stop").disabled = busy;
  el("history").disabled = busy || running;
  set("cost", r.mode === "live" ? "Live LLM uses API tokens during diagnosis. Healthy checks run locally." :
    "The scripted planner uses local rules and makes no LLM calls.");
}

function chart(rows, field, target) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 180 40");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("aria-hidden", "true");
  const draw = (name, attributes) => {
    const child = document.createElementNS(svg.namespaceURI, name);
    for (const [key, value] of Object.entries(attributes)) child.setAttribute(key, value);
    svg.append(child);
  };
  const points = rows.map(row => row.sample[field]);
  const max = Math.max(...points, target, 1) * 1.1;
  const y = value => 36 - 32 * value / max;
  const x = i => 4 + 172 * i / Math.max(points.length - 1, 4);
  draw("line", {x1: 0, x2: 180, y1: y(target), y2: y(target), stroke: "#b7aea1", "stroke-dasharray": "5 4"});
  if (points.length) {
    draw("polyline", {points: points.map((v,i) => x(i) + "," + y(v)).join(" "), fill: "none", stroke: "#625b51", "stroke-width": 1.5});
    points.forEach((v,i) => {
      const good = minimum(field) ? v >= target : v <= target;
      draw("circle", {cx: x(i), cy: y(v), r: i === points.length - 1 ? 3.4 : 2.5, fill: good ? "#275b42" : "#a63c19"});
    });
  }
  return svg;
}

let trendTask;
function renderProof(task) {
  const base = task?.context?.baseline;
  const current = task?.latest;
  const comparable = base && base.config.rate === task.goal.rate;
  const changed = comparable && base.generation !== task.generation;
  const rows = (task?.samples || []).filter(row => row.generation === task.generation).slice(-2);
  el("proof").hidden = !current && !changed;
  if (trendTask !== task?.id) {
    trendTask = task?.id;
    el("trends").open = !task;
  }
  if (el("proof").hidden) return;

  const goal = task.goal;
  const checks = isEncoding(task) ? encodingMetrics : isLinux(task) ? linuxMetrics.slice(0, goal.min_read ? 3 : 2) :
    isGame(task) ? gameMetrics : [...metricDefs, ["correct", "Correct answers", "", "correct_percent", "output"]];
  const passed = row => checks.filter(def => !row.failed.includes(def[4])).length;
  const countNow = current ? passed(current) : 0;
  const score = el("score");
  score.dataset.tone = !current ? "pending" : countNow === checks.length ? "pass" : "miss";
  score.textContent = current ? countNow + " of " + checks.length + " targets met" : "Waiting for a new measurement";
  const cfg = isEncoding(task) ? encodingLabel : isLinux(task) ? linuxLabel : isGame(task) ? graphics : c => c.workers + " workers × " + c.batch + " pages";
  set("comparison", changed ? cfg(base.config) + " → " + cfg(task.config) : "Current configuration");

  const columns = changed ? [base, ...rows] : rows.slice();
  while (columns.length < (changed ? 3 : 2)) columns.push(null);
  const header = node("tr");
  header.append(node("th", "Target"));
  columns.forEach((row, i) => {
    const cell = node("th", changed && i === 0 ? "Before" : row ? "Window " + row.sequence : "Pending");
    if (row) cell.append(node("small", passed(row) + "/" + checks.length + " met"));
    header.append(cell);
  });
  const body = node("tbody");
  for (const [key, name, unit, limit, check] of checks) {
    const line = node("tr");
    const heading = node("th", name);
    heading.scope = "row";
    const target = key === "correct" ? "100%" : (minimum(key) ? "≥ " : "≤ ") + goal[limit] + " " + unit;
    heading.append(node("small", target));
    line.append(heading);
    for (const row of columns) {
      const cell = node("td", "—");
      if (row) {
        const miss = row.failed.includes(check);
        const value = key === "correct" ? row.sample.correct + "/" + row.sample.requests : row.sample[key];
        cell.dataset.tone = miss ? "miss" : "pass";
        cell.textContent = (miss ? "✕ " : "✓ ") + value;
        cell.setAttribute("aria-label", (miss ? "Missed, " : "Passed, ") + value + " " + unit);
      }
      line.append(cell);
    }
    body.append(line);
  }
  const head = node("thead");
  head.append(header);
  el("constraints").replaceChildren(head, body);
  const impact = el("impact");
  impact.hidden = !(changed && current);
  if (!impact.hidden && isLinux(task)) {
    impact.textContent = "CPU " + base.sample.cpu + "% → " + current.sample.cpu + "% · Input " +
      reading(base.sample.read_mib_s, "") + " → " + reading(current.sample.read_mib_s, " MiB/s");
    return;
  }
  if (!impact.hidden && (isGame(task) || isEncoding(task))) {
    const diff = key => {
      const value = current.sample[key] - base.sample[key];
      return (value > 0 ? "+" : "") + value.toFixed(1);
    };
    impact.textContent = "Since baseline · " + diff("fps") + " FPS · CPU " + diff("cpu") +
      " percentage points · RAM " + diff("peak_mib") + " MiB";
    return;
  }
  if (!impact.hidden) {
    const delta = current.sample.peak_mib - base.sample.peak_mib;
    const saved = Math.abs(delta / base.sample.peak_mib * 100).toFixed(1);
    const speed = current.sample.p95_ms - base.sample.p95_ms;
    const ram = delta ? "Peak RAM " + (delta < 0 ? "fell " : "rose ") + saved + "%" : "Peak RAM held steady";
    const latency = speed ? "p95 latency " + (speed < 0 ? "fell " : "rose ") + Math.abs(speed).toFixed(1) + " ms" : "p95 latency held steady";
    impact.textContent = ram + " and " + latency + " compared with the starting settings.";
  }
}

function renderMetrics(task) {
  renderProof(task);
  const r = form();
  const goal = task?.goal || {...r, min_rps: r.rate * .9, max_queued: 0};
  const current = task?.latest;
  const baseline = task?.context?.baseline;
  const rows = (task?.samples || []).filter(row => row.config.rate === goal.rate).slice(-20);
  const game = task ? isGame(task) : r.workload === "game";
  const linux = task ? isLinux(task) : r.workload === "linux";
  const encoding = task ? isEncoding(task) : r.workload === "encoding";
  el("linux-definition").hidden = !linux;
  el("bottleneck").hidden = !(linux || isLinuxGame(task)) || !current;
  if (isLinuxGame(task) && current) {
    const sys = current.sample.linux;
    set("signals", sys.signals.join(" "));
    set("linux-info", task.logical_cpus + " logical CPUs · " + linuxDetail(sys));
  }
  if (linux && current) {
    const m = current.sample;
    set("signals", m.signals.join(" "));
    set("linux-info", linuxDetail(m) + " · I/O weight " + (task.io_supported ? task.config.io_weight : "unavailable"));
  }
  el("game-definition").hidden = !game;
  el("search-definition").hidden = game || linux || encoding;
  el("metrics").classList.toggle("game-metrics", game);
  const metrics = encoding ? encodingMetrics : linux ? linuxMetrics.slice(0, goal.min_read ? 3 : 2) : game ? gameMetrics : metricDefs;
  el("metrics").replaceChildren(...metrics.map(([key, label, unit, limit, check]) => {
    const box = node("div", undefined, "metric");
    if (current) box.dataset.tone = current.failed.includes(check) ? "danger" : "success";
    box.append(node("h3", label), node("strong", current ? current.sample[key] : "—"),
      node("p", (minimum(key) ? "≥ " : "≤ ") + goal[limit] + " " + unit), chart(rows, key, goal[limit]));
    if (baseline && baseline.config.rate === goal.rate && baseline.generation !== task.generation) {
      box.append(node("p", "Started at " + baseline.sample[key]));
    }
    return box;
  }));
  set("answers", current ? current.sample.correct + " of " + current.sample.requests + " correct · " +
    current.sample.cpu_ms + " ms CPU" : "Checking for 100% correct results");
  set("checks", (task?.passes || 0) + " / 2 windows passed");
  if (encoding) {
    const m = current?.sample;
    set("answers", m ? (m.busy ? "Busy" : "Quiet") + " · " + (m.clip_seconds === 60 ? "Scored segment " : "Probe ") +
      (m.index + 1) + " · " + m.frames + " frames in " + m.seconds + " s" : "Waiting for a measured clip");
    if (task?.segments) set("checks", task.segments.filter(row => !row.failed.length).length +
      " passed · " + task.segments.length + "/10 scored");
  }
  if (linux) set("answers", current ? current.sample.seconds + " s window · " +
    reading(current.sample.throttles, " periods throttled") : "Waiting for Linux measurements");
  if (game) set("answers", current ? current.sample.frames + " frames in " + current.sample.seconds +
    " s · " + current.sample.renderer.gpu : task?.active ? "Waiting for rendered frames…" : "Godot TPS");
}

function renderSources(task) {
  const sources = task?.sources || [];
  const key = JSON.stringify(sources);
  if (docKey !== key) {
    docKey = key;
    el("sources").replaceChildren(...sources.map(source => {
      const d = node("details");
      d.append(node("summary", source.heading || source.title));
      if (source.section) d.append(node("p", source.section));
      d.append(node("p", source.excerpt));
      if (source.url && /^https:\/\/(docs\.(python\.org|kernel\.org|godotengine\.org)|ffmpeg\.org)\//.test(source.url)) {
        const link = node("a", new URL(source.url).hostname + " ↗");
        link.href = source.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        d.append(link, node("p", (source.cached ? "Cached · " : "Read · ") + new Date(source.read_at).toLocaleString()));
      } else {
        d.append(node("p", source.source));
      }
      return d;
    }));
  }
  const ctx = task?.context;
  const available = !!ctx?.goal;
  set("memory-summary", available ? count(ctx.prior_results.length, "previous outcome") + " · " +
      count(ctx.trials.length, "result") + " · " + count(sources.length, "passage") :
      "The planner receives the goal, measurements, retrieved guidance and results from earlier trials.");
  el("context-detail").hidden = !available;
  if (available) set("context", JSON.stringify(ctx, null, 2));
}

function renderLog(task) {
  const filter = el("filter").value;
  const key = [task?.id, task?.events.at(-1)?.id, filter].join("/");
  if (logKey === key) return;
  logKey = key;
  const rows = (task?.events || []).filter(row => {
    if (filter === "all") return true;
    if (filter === "tool") return !!row.tool;
    if (filter === "docs") return ["rag", "web"].includes(row.kind);
    if (filter === "outcome") return ["rollback", "verified"].includes(row.kind);
    return row.kind === filter;
  }).reverse();
  const list = el("events");
  const old = new Map(Array.from(list.children, li => [li.dataset.key, li]));
  const anchor = list.scrollTop > 10 ? Array.from(list.children).find(li => li.getBoundingClientRect().bottom >= list.getBoundingClientRect().top) : null;
  const before = anchor?.getBoundingClientRect().top;
  list.replaceChildren(...rows.map(row => {
    const id = task.id + "/" + row.id;
    if (old.has(id)) return old.get(id);
    const li = node("li");
    li.dataset.key = id;
    const meta = node("div");
    const [kind,tone] = kinds[row.kind];
    const badge = node("span", kind, "badge");
    badge.dataset.tone = tone;
    meta.append(badge, node("time", new Date(row.at).toLocaleTimeString([], {hour12: false})));
    const body = node("div");
    body.append(node("h3", row.title), node("p", row.detail));
    if (row.tool || Object.keys(row.data).length) {
      const detail = node("details");
      detail.append(node("summary", row.tool || "Inspect data"),
                    node("pre", JSON.stringify(row.data, null, 2)));
      body.append(detail);
    }
    li.append(meta, body);
    return li;
  }));
  if (anchor && anchor.isConnected) list.scrollTop += anchor.getBoundingClientRect().top - before;
  else list.scrollTop = 0;
  el("empty").hidden = rows.length > 0;
  set("empty", task ? "No matching events yet." : "Start a task to see measurements, decisions and tool results.");
}

function render(task) {
  shown = task;
  controls();
  if (task && !task.active && !selected && (form().workload !== task.request.workload ||
      (isGame(task) && form().host !== (task.request.host || "windows")))) task = null;
  const cfg = task?.config;
  const game = task ? isGame(task) : form().workload === "game";
  set("environment", game ? "Windows · Godot TPS · Live graphics tuning" : source + " · Repeated searches on a fixed report snapshot");
  set("status", statuses[task?.status] || "Ready");
  el("status").dataset.tone = ["completed", "monitoring"].includes(task?.status) ? "success" :
    ["failed", "interrupted"].includes(task?.status) ? "danger" :
    ["watching", "needs_review"].includes(task?.status) ? "warning" : task?.active ? "info" : "neutral";
  set("current", cfg ? cfg.workers + " workers × " + cfg.batch + " pages" : "Search replica");
  set("process", cfg ? task.platform + " · " + cfg.rate + " requests/s · " +
    (task.active ? "PID " : "Last PID ") + task.pid + " · " + count(task.windows, "window") :
    "A fresh process measures each configuration.");
  set("summary", task?.summary || "Choose a starting workload. The planner will test changes if a target is missed.");
  if (task ? isEncoding(task) : form().workload === "encoding") {
    set("environment", source + " · FFmpeg · Linux CPU encoding");
    set("current", cfg ? encodingLabel(cfg) : "FFmpeg H.264");
    set("process", task ? task.platform + " · " + count(task.windows, "measurement") :
      "The agent can tune preset, threads, quality, CPU quota and weight.");
  }
  if (task ? isLinux(task) : form().workload === "linux") {
    set("environment", source + " · Linux process discovery and resource control");
    set("current", cfg ? linuxLabel(cfg) : "Linux resource control");
    set("process", task ? task.platform + (task.active ? " · PID " : " · Last PID ") + task.pid +
      " · " + count(task.windows, "window") : "Measure the baseline, tune one scope and verify two fresh windows.");
  }
  if (game) {
    if (task ? isLinuxGame(task) : form().host === "linux")
      set("environment", source + " · Godot TPS · Graphics and Linux resource controls");
    set("current", cfg ? graphics(cfg) : "Godot TPS");
    set("process", task ? (task.active ? "PID " : "Last PID ") + task.pid + " · " + count(task.windows, "window") : "");
  }
  set("usage", task ? task.model + " · " + count(task.calls, "model call") + " · " + task.tokens.toLocaleString() +
    " tokens · Check " + task.episode + " · Trial " + task.attempt + "/" + task.request.max_trials : "Newest first");
  set("task-id", task ? "Task " + task.id : "No task selected");
  el("export").hidden = !task;
  if (task) {
    el("export").href = endpoint + "/" + task.id;
    el("export").download = "forkos-performance-" + task.id + ".json";
  }
  renderMetrics(task);
  renderSources(task);
  renderLog(task);
}

async function refresh() {
  const pending = ++version;
  const data = await request(endpoint);
  if (pending !== version) return;
  const previous = selected && !data.task?.active ? await request(endpoint + "/" + selected) : null;
  if (pending !== version) return;
  if (!historyKey && !data.task?.active) {
    const workload = new URLSearchParams(location.search).get("workload");
    if (workload === "encoding" || (!workload && isEncoding(data.task))) {
      el("workload").value = "encoding";
    } else if (workload === "linux" || (!workload && isLinux(data.task))) {
      el("workload").value = "linux";
    } else if (workload === "game-linux" || (!workload && isLinuxGame(data.task))) {
      el("workload").value = "game-linux";
      el("graphics").value = "balanced";
      el("duration").value = "monitor";
    } else if (workload === "game" || (!workload && isGame(data.task))) {
      el("workload").value = "game";
      el("duration").value = "monitor";
    }
  }
  if (latest?.active && !data.task?.active) discoveryStarted = false;
  latest = data.task;
  source = data.source;
  if (latest?.active) selected = "";
  const key = JSON.stringify(data.history);
  if (historyKey !== key) {
    historyKey = key;
    const items = data.history.slice(1).map(item => new Option(
        new Date(item.started).toLocaleString() + " · " + statuses[item.status], item.id));
    el("history").replaceChildren(new Option("Latest task", ""), ...items);
  }
  el("history").value = selected;
  render(previous || latest);
}

async function act(path, body) {
  if (busy) return;
  version++;
  busy = true;
  error();
  controls();
  try {
    if (path) {
      latest = await request(path, body);
      render(latest);
    }
    await refresh();
  } catch (err) {
    error(err.message);
  } finally {
    busy = false;
    controls();
  }
}

el("settings").addEventListener("submit", event => {
  event.preventDefault();
  if (selected) {
    selected = "";
    act();
  } else act(endpoint, form());
});
el("stop").onclick = () => act(endpoint + "/" + latest.id + "/stop", {});
el("switch").onclick = () => act(endpoint + "/" + latest.id + "/load", {rate: latest.goal.rate === 20 ? 60 : 20});
el("settings").oninput = event => {
  if (event.target.id === "workload" && event.target.value === "game-linux") {
    linuxSetup = null;
    el("graphics").value = "balanced";
  }
  if (event.target.id === "workload") el("duration").value = event.target.value.startsWith("game") ? "monitor" : "once";
  if (event.target.id === "linux-target") el("linux-read").value = event.target.value.includes("-") ? 0 : 5;
  if (event.target.id === "workload" || !shown) render(shown);
  else controls();
};
el("filter").onchange = () => renderLog(shown);
el("history").onchange = () => { selected = el("history").value; act(); };

async function poll() {
  try {
    if (!enabled) {
      const config = await request("/api/config");
      el("mode").options[0].disabled = !config.llm_available;
      el("mode").value = config.default_mode;
      enabled = true;
    }
    if (!busy) await refresh();
    if (el("error").dataset.connection) {
      error();
      delete el("error").dataset.connection;
    }
  } catch {
    error("Connection lost. Retrying the console…");
    el("error").dataset.connection = "lost";
  } finally {
    setTimeout(poll, latest?.active ? 750 : 3000);
  }
}
poll();
