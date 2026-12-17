"use strict";
const $ = id => document.getElementById(id);
const icons = {
  menu: "M3 5h18M3 12h18M3 19h18",
  cube: "M12 2 3 7v10l9 5 9-5V7zM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5",
  down: "m6 9 6 6 6-6", right: "m9 6 6 6-6 6", left: "m15 6-6 6 6 6",
  book: "M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14",
  info: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 11v5M12 7h.01",
  keyboard: "M4 5h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V7q0-2 2-2M6 9h.1M10 9h.1M14 9h.1M18 9h.1M6 12h.1M10 12h.1M14 12h.1M18 12h.1M8 15h8",
  filter: "M3 7h5m4 0h9M3 17h9m4 0h5M8 5h4v4H8zM12 15h4v4h-4z",
  search: "M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0M16 16l5 5",
  eye: "M1.5 12Q12-5 22.5 12q-10.5 17-21 0M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  layers: "M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5",
  code: "m7 7-5 5 5 5m10-10 5 5-5 5M14 4l-4 16",
  x: "M6 6l12 12M6 18 18 6",
  terminal: "M4 6l6 6-6 6M12 18h8",
  image: "M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2M3 17l5-5 4 4 5-6 4 5M10 8a1.5 1.5 0 1 1-3 0 1.5 1.5 0 1 1 3 0",
  message: "M3 5q0-2 2-2h14q2 0 2 2v11q0 2-2 2H8l-5 4z",
  brain: "M12 5a3 3 0 0 0-6 0q-3 1-2 5-4 4 1 7 0 5 5 4 2-.5 2-3V5a3 3 0 0 1 6 0q3 1 2 5 4 4-1 7 0 5-5 4-2-.5-2-3M6 5q0 3 2 3m10-3q0 3-2 3M5 17q0-3 3-3m11 3q0-3-3-3",
  user: "M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21v-2a8 6 0 0 1 16 0v2",
  chart: "M5 20v-6M12 20V4M19 20V9",
  clock: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 6v6l4 2",
  result: "M20 5v6q0 3-3 3H4m5 5-5-5 5-5",
  copy: "M10 9h9q2 0 2 2v9q0 1-2 1h-9q-2 0-2-2v-8q0-2 2-2M15 6V4q0-1-2-1H5q-2 0-2 2v9q0 1 2 1",
  check: "m4 12 5 5L20 6",
  alert: "M12 3 1.5 21h21zM12 10v4m0 3h.01",
  token: "M3 7a9 4 0 1 0 18 0 9 4 0 1 0-18 0v10a9 4 0 0 0 18 0V7M3 12a9 4 0 0 0 18 0",
};
const icon = name => `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[name]}"/></svg>`;
document.querySelectorAll("[data-icon]").forEach(el => el.insertAdjacentHTML("afterbegin", icon(el.dataset.icon)));
const esc = value => String(value ?? "").replace(/[&<>"']/g, c =>
  ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"})[c]);
const pretty = value => JSON.stringify(value, null, 2);
const fmt = value => Number.isFinite(value) ? value.toLocaleString("en-US") : "—";
const clock = value => value == null ? "—" : [value / 3600, (value / 60) % 60, value % 60]
  .map(n => String(Math.floor(Math.max(0, n))).padStart(2, "0")).join(":");
const latency = value => value == null ? "—" : value < 1000 ? Math.round(value) + " ms" : (value/1000).toFixed(2) + " s";
const task = run => run.task?.replaceAll("_", " ").replace(/\b\w/g, x => x.toUpperCase()).replace(/\bPc\b/g, "PC") || run.name;
const date = run => run.launched_at ? new Date(run.launched_at).toLocaleString("en-GB", {
  timeZone:"Asia/Shanghai", month:"short", day:"numeric", year:"numeric", hour:"2-digit", minute:"2-digit", second:"2-digit"
}) : "";
const itemCount = n => n + (n === 1 ? " item" : " items");
const path = name => `/api/${encodeURIComponent($("run").value)}/${name}`;
const file = name => path("file/" + name.split("/").map(encodeURIComponent).join("/"));
const empty = text => `<p class="empty">${esc(text)}</p>`;
const note = text => `<p class="notice">${esc(text)}</p>`;
const list = values => `<dl>${Object.entries(values).map(([k,v]) =>
  `<div><dt>${esc(k)}</dt><dd>${esc(v ?? "—")}</dd></div>`).join("")}</dl>`;
async function get(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error("Couldn’t load this recording. Refresh to check for new files.");
  return res.json();
}

let runs, run, data, number, detail, tab = "agent", scope = "step", generation = 0;
let filtered = [], hits = null, searchTimer;
const step = () => data.steps[number-1];
const toolIcon = label => ({"view_image":"image", "write_stdin":"keyboard", "Message":"message",
  "Failed":"alert", "Response":"brain"})[label] || "terminal";

async function loadRun(initial) {
  const version = ++generation;
  run = runs.find(r => r.name === $("run").value);
  $("task").textContent = task(run);
  $("launch").textContent = date(run);
  $("model").textContent = run.model || "";
  $("run").title = run.name;
  $("search").value = $("filter").value = "";
  $("list").innerHTML = $("inspector").innerHTML = "";
  $("heading").hidden = true;
  $("content").innerHTML = empty("Loading steps…");
  hits = data = detail = null;
  try {
    const index = await get(path("index"));
    if (version !== generation) return;
    data = index;
    if (!data.steps.length) {
      $("content").innerHTML = empty("No model requests recorded for this run yet.");
      return;
    }
    $("heading").hidden = false;
    renderList();
    go(initial > 0 && initial <= data.steps.length ? initial : 1);
  } catch (err) {
    if (version === generation) $("content").innerHTML = empty(err.message);
  }
}

async function renderList() {
  if (!data) return;
  const filter = $("filter").value;
  $("filterLabel").textContent = $("filter").selectedOptions[0].text;
  const byInput = ["images", "resets"].includes(filter);
  if (byInput && !data.changes) {
    const selected = data;
    $("list").innerHTML = empty("Checking request inputs…");
    try {
      selected.changes = await get(path("changes"));
    } catch (err) {
      if (selected === data && filter === $("filter").value) $("list").innerHTML = empty(err.message);
      return;
    }
    if (selected !== data || filter !== $("filter").value) return;
  }
  filtered = [];
  const items = data.steps.map((s, i) => {
    const n = i + 1;
    if (hits && !hits.has(n)) return "";
    const issue = s.state !== "completed" || s.tool_error;
    if (byInput) {
      if (!data.changes[filter].includes(n)) return "";
    } else if (filter === "issues") {
      if (!issue) return "";
    } else if (filter && !s[filter] && !s.tools.includes(filter)) return "";
    filtered.push(n);
    const title = s.tools[0] || (s.message ? "Message" : s.state === "failed" ? "Failed" : "Response");
    const glyph = issue ? "alert" : toolIcon(title);
    const extra = s.tools.length > 1 ? `<small>+${s.tools.length - 1}</small>` : "";
    return `<button id="s${n}" data-step="${n}" class="step" title="${esc(s.preview)}">
      <span class="num">${String(n).padStart(3, "0")}</span>
      <span class="action ${glyph}">${icon(glyph)}<strong>${esc(title)}</strong>${extra}</span>
      <time>${clock(s.seconds)}</time>
      <span class="preview">${esc(s.preview)}</span>
    </button>`;
  });
  $("list").innerHTML = items.join("") || empty("No matching steps");
  $("count").textContent = filtered.length;
  highlight(false);
}

function highlight(reveal) {
  $("list").querySelector("[aria-current]")?.removeAttribute("aria-current");
  const active = $("s" + number);
  active?.setAttribute("aria-current", "step");
  if (active && reveal) active.scrollIntoView({block:"nearest"});
  $("prev").disabled = !filtered.some(n => n < number);
  $("next").disabled = !filtered.some(n => n > number);
}

function move(direction) {
  const n = direction > 0 ? filtered.find(n => n > number) : filtered.findLast(n => n < number);
  if (n) go(n);
}

async function go(n) {
  if (!data || !Number.isInteger(n) || !data.steps[n-1]) return;
  const version = ++generation;
  number = n;
  detail = null;
  panels();
  highlight(true);
  const s = step();
  $("jump").value = n;
  $("jump").style.width = (String(n).length + 0.12) + "ch";
  $("of").textContent = "/ " + data.steps.length;
  $("status").textContent = (s.state || "Unknown").replaceAll("_", " ");
  $("status").className = s.state === "completed" ? "success" : "warning";
  $("items").textContent = "";
  $("content").innerHTML = empty("Loading step…");
  document.title = `Step ${n} · ${task(run)} · Trajectory Explorer`;
  inspect();
  try {
    const result = await get(path("step/" + n));
    if (version !== generation) return;
    detail = result;
    $("items").textContent = inputItems().length;
    showTab(tab);
  } catch (err) {
    if (version === generation) $("content").innerHTML = empty(err.message);
  }
}

function showTab(view) {
  tab = view;
  document.querySelectorAll("[data-tab]").forEach(b => b.setAttribute("aria-pressed", b.dataset.tab === tab));
  if (!detail) return;
  history.replaceState(null, "", "#" + new URLSearchParams({run:run.name, step:number, view}));
  $("scroll").scrollTop = 0;
  $("content").innerHTML = ({agent:agentView, context:contextView, sim:simView, raw:rawView})[view]();
}

function plot() {
  const values = data.steps.map(s => s.usage.input);
  const max = Math.max(1, ...values);
  const x = i => i * 240 / Math.max(values.length - 1, 1);
  const y = v => 67 - (v/max)*60;
  const points = values.map((v,i) => v == null ? "" : `${x(i)},${y(v)}`).join(" ");
  return `<div class="row chart-head"><strong>Input tokens by step</strong><span>${fmt(max)} peak</span></div>
    <div id="plot" title="Click to go to a step">
      <svg viewBox="0 0 240 70" preserveAspectRatio="none">
        <defs><linearGradient id="fill" x1="0" x2="0" y1="0" y2="1"><stop stop-color="#8970ff" stop-opacity=".32"/><stop offset="1" stop-color="#8970ff" stop-opacity=".06"/></linearGradient></defs>
        <path stroke="#e7e6f0" stroke-dasharray="3 3" d="M0 7h240M0 37h240M0 67h240"/>
        <polygon fill="url(#fill)" points="0,67 ${points} 240,67"/>
        <polyline stroke="#7358e5" stroke-width="1.6" fill="none" points="${points}"/>
        <path stroke="#5d44da" d="M${x(number-1)} 1v66"/>
        ${step().usage.input == null ? "" : `<circle r="4" fill="#6248df" stroke="white" stroke-width="1.6" cx="${x(number-1)}" cy="${y(step().usage.input)}"/>`}
      </svg><output hidden></output>
    </div><div class="row axis"><span>1</span><span>${Math.ceil(values.length/2)}</span><span>${values.length}</span></div>`;
}

function inspect() {
  const s = step();
  const selection = scope === "step" ? [s] : data.steps.slice(0, scope === "run" ? data.steps.length : number);
  const sum = key => selection.reduce((n, v) => v.usage[key] == null ? n : (n || 0) + v.usage[key], null);
  const input = sum("input"), output = sum("output"), total = sum("total"), cached = sum("cached");
  const percent = (part, whole) => part == null || !whole ? "" : ` · ${+(100 * part / whole).toFixed(1)}%`;
  const missing = selection.filter(v => v.usage.total == null).length;
  const row = (name, value, kind="sub") => `<div class="row ${kind}"><span>${name}</span><b>${fmt(value)}</b></div>`;
  $("inspector").innerHTML = `<section>
    <h2>${icon("token")} Token usage</h2>
    <div class="switch">${Object.entries({step:"Step", cumulative:"To step", run:"Run"}).map(([key, name]) =>
      `<button data-scope="${key}" aria-pressed="${key === scope}">${name}</button>`).join("")}</div>
    <div class="total">${fmt(total)} <span>tokens</span></div>
    <div class="bar ${total ? "" : "absent"}"><div style="width:${total ? input / total * 100 : 0}%"></div></div>
    <div class="breakdown">
    ${row("Input", input, "in") + row("Cached" + percent(cached, input), cached)}
    ${row("Output", output, "out") + row("Reasoning" + percent(sum("reasoning"), output), sum("reasoning"))}
    </div>
    ${missing ? `<p class="hint">${scope === "step" ? "Usage not reported." : "Missing usage for " + missing + " of " + selection.length + " steps."}</p>` : ""}
    ${data.steps.some(s => s.usage.input != null) ? plot() : ""}
    </section><section>
    <h2>${icon("clock")} Timing</h2>
    ${list({"Agent time":clock(s.seconds), "Request duration":latency(s.elapsed_ms), "First byte":latency(s.first_byte_ms),
      "Simulation time":s.sim_seconds == null ? null : fmt(s.sim_seconds) + " s", "Simulation tick":fmt(s.tick)})}
    </section><section>
    <h2>${icon("layers")} Run summary</h2>
    ${list({"Model":run.model,"Effort":data.summary.effort || data.settings.effort,
      "Duration":clock(data.summary.agent_seconds), "Reward":data.summary.reward, "Actions":fmt(data.summary.actions)})}
    </section>`;
  const graph = $("plot");
  if (!graph) return;
  const position = e => Math.round(Math.min(1, Math.max(0, (e.clientX - graph.getBoundingClientRect().left) /
      graph.clientWidth)) * (data.steps.length - 1)) + 1;
  graph.onclick = e => go(position(e));
  const tip = graph.querySelector("output");
  graph.onmousemove = e => {
    const n = position(e);
    tip.textContent = `Step ${n} · ${fmt(data.steps[n-1].usage.input)} input`;
    tip.hidden = false;
  };
  graph.onmouseleave = () => tip.hidden = true;
}

// Local Markdown subset used by the workshop instructions and robot manuals.
// Escape text first. Links may only open recorded reference files.
function inline(text) {
  return esc(text).replace(/\x60([^\x60]+)\x60|\*\*([^*]+)\*\*|\[([^\]]+)\]\(([^)]+)\)/g,
    (match, code, strong, label, href) => {
      if (strong) return `<strong>${strong}</strong>`;
      if (code && data.docs.includes(code) && !code.startsWith("robot-media/"))
        return `<button data-doc="${code}"><code>${code}</code></button>`;
      if (code) return `<code>${code}</code>`;
      if (data.docs.includes(href)) return `<a href="${esc(file(href))}" target="_blank" rel="noopener">${label}</a>`;
      if (/^#[\w-]+$/.test(href)) return `<button data-anchor="${href.slice(1)}">${label}</button>`;
      return match;
    });
}

function markdown(text) {
  const lines = text.split(/\r?\n/);
  const out = [];
  for (let i=0; i<lines.length; i++) {
    const line = lines[i];
    if (!line.trim()) continue;
    const title = line.match(/^(#{1,4}) (.+)$/);
    const video = line.match(/^\[!\[([^\]]*)\]\((robot-media\/[\w.-]+)\)\]\((robot-media\/[\w.-]+)\)$/);
    if (title) {
      const level = title[1].length + 1;
      const anchor = title[2].toLowerCase().replace(/[^a-z0-9]+/g, "-");
      out.push(`<h${level} data-section="${anchor}">${inline(title[2])}</h${level}>`);
    } else if (line.startsWith("\x60\x60\x60")) {
      const start = ++i;
      while (i < lines.length && !lines[i].startsWith("\x60\x60\x60")) i++;
      out.push(block(lines.slice(start,i).join("\n")));
    } else if (line.startsWith("- ")) {
      const items = [];
      do items.push(`<li>${inline(lines[i].slice(2))}</li>`);
      while (lines[++i]?.startsWith("- "));
      i--;
      out.push(`<ul>${items.join("")}</ul>`);
    } else if (line.startsWith("|")) {
      let table = "";
      while (lines[i]?.startsWith("|")) {
        const cells = lines[i++].split("|").slice(1,-1);
        if (!cells.every(c => /^[- :]+$/.test(c))) {
          table += "<tr>" + cells.map(c => `<td>${inline(c)}</td>`).join("") + "</tr>";
        }
      }
      i--;
      out.push(`<table>${table}</table>`);
    } else if (video && data.docs.includes(video[3])) {
      out.push(`<video controls preload="none" poster="${esc(file(video[2]))}" src="${esc(file(video[3]))}" aria-label="${esc(video[1])}"></video>`);
    } else out.push(`<p>${inline(line)}</p>`);
  }
  return `<div class="markdown">${out.join("")}</div>`;
}

function block(value) {
  const text = typeof value === "string" ? value : pretty(value);
  return `<div class="codeblock"><button class="copy icon" title="Copy" aria-label="Copy">${icon("copy")}</button><pre>${esc(text)}</pre></div>`;
}

function clipped(html, limit) {
  return `<div class="clip ${limit}">${html}</div><button class="expand">Show more ${icon("down")}</button>`;
}

function toolOutput(value) {
  // Keep the native exec metadata available without hiding the actual output below it.
  const divider = "\nOutput:\n";
  const pos = value.indexOf(divider);
  if (!value.startsWith("Chunk ID:") || pos < 0) return block(value);
  const header = value.slice(0, pos);
  const code = header.match(/Process exited with code (\d+)/)?.[1];
  const seconds = header.match(/Wall time: ([\d.]+)/)?.[1];
  const meta = [code && "Exit " + code, seconds && Number(seconds) + " s"].filter(Boolean).join(" · ");
  const text = value.slice(pos + divider.length);
  return `<details class="params"><summary>${esc(meta || "Execution details")} ${icon("down")}</summary>${block(header)}</details>` +
    (text ? block(text) : '<p class="hint">Empty output</p>');
}

function picture(name, caption) {
  return `<button class="picture" data-picture="${esc(name)}"><img loading="lazy" src="${esc(file(name))}" alt="${esc(caption)}"><span>${esc(caption)}</span></button>`;
}

function parts(value, render, caption) {
  if (!Array.isArray(value)) return typeof value === "string" ? render(value) : block(value);
  return value.map(p => {
    if (typeof p === "string") return render(p);
    if (typeof p?.text === "string") return render(p.text);
    const media = p?.image_url || p?.file_data || p;
    if (media?.$media) {
      const name = media.$media;
      if (media.mime_type?.startsWith("image/") || p.type === "input_image")
        return picture(name, caption || name.split("/").pop());
      return `<a href="${esc(file(name))}" target="_blank" rel="noopener">${esc(name)}</a>`;
    }
    return block(p);
  }).join("");
}

function card(glyph, title, content, meta="", open=true) {
  return `<details class="card" ${open ? "open" : ""}>
      <summary><span class="tile ${glyph}">${icon(glyph)}</span><strong>${esc(title)}</strong>
      <span class="meta">${esc(meta)}</span>${icon("down")}</summary>
      <div class="body">${content}</div></details>`;
}

function group(label, extra="") {
  return `<div class="group">${esc(label)}<span></span>${extra}</div>`;
}

function inputItems() {
  const items = detail.request.input ?? [];
  return Array.isArray(items) ? items : [items];
}

function argumentsOf(item) {
  const raw = item.arguments ?? item.input;
  try { return JSON.parse(raw); } catch { return raw; }
}

function describe(item, calls) {
  if (typeof item === "string") return ["user", "User", markdown(item)];
  const {type="", role, content} = item;
  if (type.endsWith("_call_output")) {
    const call = calls.get(item.call_id);
    const caption = call && argumentsOf(call)?.path;
    return ["result", call?.name || "Tool result", parts(item.output, toolOutput, caption), "Tool result"];
  }
  if (type.endsWith("_call")) {
    const args = argumentsOf(item);
    const command = args?.cmd || args?.path;
    const details = command ? `<details class="params"><summary>Arguments ${icon("down")}</summary>${block(args)}</details>` : "";
    return [toolIcon(item.name), item.name || type, block(command || args || item) + details, "Tool call"];
  }
  if (type === "reasoning") {
    const text = [...(content || []), ...(item.summary || [])];
    const body = text.length ? parts(text, value => `<p class="prose">${esc(value)}</p>`)
      : '<p class="hint">No readable reasoning was returned.</p>';
    return ["brain", "Reasoning", body, content?.length ? "Provider" : "Summary"];
  }
  if (role || type === "message") {
    const user = role === "user", assistant = role === "assistant";
    const title = user ? (/^<environment_context>/.test(content?.[0]?.text) ? "Environment" : "User prompt")
      : assistant ? "Agent message" : role === "developer" ? "Developer instructions" : role || "Message";
    return [user ? "user" : assistant ? "message" : "layers", title, parts(content, markdown), item.phase || role];
  }
  return ["code", type || "Input", block(item)];
}

function agentView() {
  const {request, response, previous, common, results} = detail;
  const items = inputItems();
  const calls = new Map(items.filter(item => item?.call_id && item.name).map(item => [item.call_id, item]));
  const changed = previous > common;
  let html = group("Agent input", `<button data-view="context">Full context · ${itemCount(items.length)} ${icon("right")}</button>`);
  if (changed) html += note(`Context changed. Only ${common} of ${previous} earlier items match the start of this request.`);
  if (request.instructions) html += card("layers", "Instructions", markdown(request.instructions), "", false);
  let shown = 0;
  for (const item of items.slice(common)) {
    // A new prompt often replays the prior completion. Keep that in Full context.
    if (!changed && previous && (item.role === "assistant" || item.type === "reasoning" || item.type?.endsWith("_call"))) continue;
    const [glyph,title,body,meta] = describe(item, calls);
    if (title === "Developer instructions" || title === "Environment") continue;
    shown++;
    const long = title === "User prompt" && body.length > 700;
    html += card(glyph, title, long ? clipped(body, "input") : body, meta);
  }
  if (!shown) html += `<p class="hint">${items.length ? "No new user message or tool result in this request." : "No input items recorded."}</p>`;
  if (number === 1 || changed) {
    const instructions = items.filter(i => i.role === "developer").length;
    html += `<button class="context-link" data-view="context">${icon("layers")}
      ${instructions} developer messages · ${request.tools?.length || 0} tools · Request settings ${icon("right")}</button>`;
  }
  html += group("Model output");
  if (step().tool_error) html += note("A tool exited with a nonzero code or has no recorded return. Check the results below.");
  if (response.error) html += note(typeof response.error === "string" ? response.error : pretty(response.error));
  for (const item of response.output) {
    const [glyph,title,body,meta] = describe(item, calls);
    html += card(glyph, title, glyph === "brain" && body.length > 850 ? clipped(body,"reason") : body, meta);
    if (!item.call_id) continue;
    const result = results[item.call_id];
    if (!result) {
      html += '<p class="hint">No matching tool result recorded.</p>';
      continue;
    }
    const label = result.next_step ? `Input to step ${number + 1}` : "Session record";
    const output = parts(result.item.output, toolOutput, argumentsOf(item)?.path);
    html += card("result", "Tool result", output, label, step().tool_error);
  }
  if (!response.output.length) html += empty("No response items recorded.");
  return html;
}

function contextView() {
  const {input, tools, instructions, ...settings} = detail.request;
  const items = inputItems();
  const calls = new Map(items.filter(item => item?.call_id && item.name).map(item => [item.call_id, item]));
  const context = items.map((item,i) => {
    const [glyph, label, body] = describe(item, calls);
    const suffix = i < detail.common ? "" : " · New";
    return card(glyph, label, body, `#${i+1}${suffix}`, false);
  });
  return group("Request") + (instructions ? card("layers", "Instructions", markdown(instructions)) : "") +
    card("terminal", "Available tools", block(tools || []), `${tools?.length || 0} definitions`, false) +
    card("code", "Request settings", block(settings), "", false) +
    group("Input in request order", '<button id="toggleAll">Expand all</button>') +
    `<div class="find"><input type="search" id="find" placeholder="Find in context…" aria-label="Find in context">
      <label><input id="added" type="checkbox">New only</label><span id="found">${itemCount(items.length)}</span></div>` +
    `<div id="contextItems">${context.join("")}</div>`;
}

function filterContext() {
  const query = $("find").value.toLowerCase();
  let found = 0;
  Array.from($("contextItems").children).forEach((el, i) => {
    el.hidden = ($("added").checked && i < detail.common) || !el.textContent.toLowerCase().includes(query);
    if (!el.hidden) found++;
  });
  $("found").textContent = itemCount(found);
}

function rawView() {
  const link = detail.events ? `<a target="_blank" rel="noopener" href="${path("events/" + number)}">Open event stream ↗</a>` : "";
  return group("Recorded data", link) +
    card("code", "Metadata", block(detail.metadata)) +
    card("code", "Request", block(detail.request), "", false) +
    card("code", "Response", block(detail.response), "", false) +
    (detail.native ? card("token", "Native token usage", block(detail.native), "", false) : "");
}

function simView() {
  const active = detail;
  get(path("sim/" + number)).then(({frame, exchanges}) => {
    if (active !== detail || tab !== "sim") return;
    const photos = cameras => `<div class="photos">${Object.entries(cameras).map(([name,path]) =>
      picture(path, name.replaceAll("_"," "))).join("")}</div>`;
    let html = '<p class="hint">These records show what the simulator returned to scripts. Only images and text in the request reached the model.</p>';
    if (frame) html += group("Last public view at step start", `Tick ${fmt(frame.tick)}`) + photos(frame.cameras);
    html += group("Exchanges before next step", String(exchanges.length));
    $("content").innerHTML = html + (exchanges.length ? "" : empty("No simulator exchanges during this step."));
    for (const e of exchanges) {
      $("content").insertAdjacentHTML("beforeend", card("cube",
        `${e.method} ${e.path}${e.action_id != null ? " · Action " + e.action_id : ""}`, "",
        `${e.status} · Tick ${fmt(e.tick)}`, false));
      const el = $("content").lastElementChild;
      el.ontoggle = () => {
        if (!el.open || el.querySelector(".body").childElementCount) return;
        const images = Object.entries(e.response?.cameras || {}).filter(([,c]) => c.png_path);
        const feedback = e.response?.execution_feedback;
        el.querySelector(".body").innerHTML =
          photos(Object.fromEntries(images.map(([name,c]) => [name, "simulator/" + c.png_path]))) +
          (feedback ? block(feedback) : "") + block(e);
      };
    }
  }).catch(err => {
    if (active === detail && tab === "sim") $("content").innerHTML = empty(err.message);
  });
  return empty("Loading simulator records…");
}

function modal(title, html, kind="") {
  $("dialogTitle").textContent = title;
  $("dialogBody").innerHTML = html;
  $("dialog").className = kind;
  if (!$("dialog").open) $("dialog").showModal();
  $("dialogBody").scrollTop = 0;
}

async function manuals(name) {
  if (!data) return;
  const docs = data.docs.filter(d => !d.startsWith("robot-media/"));
  const labels = {
    "assembly-manual.pdf":"Assembly manual", "robot-manual.md":"Robot manual",
    "input/instruction.md":"Task prompt", "instruction.md":"Workspace instructions", "client.py":"Python client"
  };
  name ||= docs.includes("assembly-manual.pdf") ? "assembly-manual.pdf" : docs[0];
  if (!name) return modal("Manuals", empty("No workspace manuals or task instructions were saved in this run."));
  modal("Manuals & references", `<div class="documents">
    <select id="document" aria-label="Reference file">${docs.map(d =>
      `<option value="${esc(d)}" ${d===name?"selected":""}>${esc(labels[d] || d)}</option>`).join("")}</select>
    <a href="${esc(file(name))}" target="_blank" rel="noopener">${esc(name)} ↗</a></div>
    <div id="documentBody"></div>`, "references");
  $("document").onchange = e => manuals(e.target.value);
  const body = $("documentBody");
  if (name === "assembly-manual.pdf" && data.manual_pages) {
    const controls = document.createElement("div");
    controls.className = "buttons";
    $("document").after(controls);
    const page = n => {
      controls.innerHTML = `<button class="icon" aria-label="Previous page" ${n===1?"disabled":""}>${icon("left")}</button>
        Page ${n} / ${data.manual_pages}
        <button class="icon" aria-label="Next page" ${n===data.manual_pages?"disabled":""}>${icon("right")}</button>`;
      controls.firstElementChild.onclick = () => page(n-1);
      controls.lastElementChild.onclick = () => page(n+1);
      body.scrollTop = 0;
      body.innerHTML = `<img class="page" src="${path("manual/" + n)}" alt="Assembly manual, page ${n}">`;
      body.firstElementChild.onclick = e => e.target.classList.toggle("zoomed");
      body.firstElementChild.onerror = () => body.innerHTML = empty("Preview unavailable. Open the PDF using the link above.");
    };
    page(1);
    return;
  }
  if (name.endsWith(".pdf")) {
    body.innerHTML = `<iframe title="Assembly manual" src="${esc(file(name))}"></iframe>`;
    return;
  }
  const response = await fetch(file(name));
  const text = await response.text();
  body.innerHTML = name.endsWith(".md") ? markdown(text) : block(text);
}

function panels(id) {
  for (const panel of ["steps", "inspector"]) $(panel).classList.toggle("visible", panel === id);
  $("shade").hidden = !id;
}

$("menu").onclick = () => panels("steps");
$("metrics").onclick = () => panels("inspector");
$("shade").onclick = () => panels();
$("prev").onclick = () => move(-1);
$("next").onclick = () => move(1);
$("list").onclick = e => go(Number(e.target.closest("button")?.dataset.step));
$("run").onchange = () => loadRun(1);
$("tabs").onclick = e => {
  const view = e.target.closest("button")?.dataset.tab;
  if (view) showTab(view);
};
$("inspector").onclick = e => {
  const selected = e.target.closest("[data-scope]");
  if (selected) {
    scope = selected.dataset.scope;
    inspect();
  }
};
$("filter").onchange = renderList;
$("search").oninput = () => {
  clearTimeout(searchTimer);
  const q = $("search").value.trim(), active = data;
  if (!q) {
    hits = null;
    renderList();
  } else if (data) {
    searchTimer = setTimeout(async () => {
      const matches = await get(path("search?" + encodeURIComponent(q)));
      if (data === active && q === $("search").value.trim()) {
        hits = new Set(matches);
        renderList();
      }
    }, 120);
  }
};
$("jump").onfocus = e => {
  e.target.style.width = (String(data.steps.length).length + 0.5) + "ch";
  e.target.select();
};
$("jump").onchange = e => go(Number(e.target.value));
$("jump").onblur = e => {
  e.target.value = number;
  e.target.style.width = (String(number).length + 0.12) + "ch";
};
$("jump").onkeydown = e => {
  if (e.key === "Escape") e.target.value = number;
  if (["Enter","Escape"].includes(e.key)) e.target.blur();
};
$("docs").onclick = () => manuals();
$("info").onclick = () => {
  if (!data) return;
  const s = data.summary;
  modal("Run details", `<p class="filename">${esc(run.name)}</p>` +
    list({"Model":run.model, "Task":task(run), "Launched (Shanghai)":date(run), "Seed":s.seed,
      "Status":s.status, "Valid run":s.valid_run, "Reward":s.reward,
      "Completed":s.completed == null ? null : `${s.completed} / ${s.target ?? "—"}`,
      "Agent time":clock(s.agent_seconds), "Budget":clock(s.budget_seconds), "Exception":s.exception,
      "Termination":s.reason, "Tool calls":s.tool_calls, "Actions":s.actions, "Rejected actions":s.rejected}) +
    (s.errors || []).map(note).join("") +
    card("code", "Run settings", block(data.settings), "", false) +
    card("code", "Summary", block(s), "", false));
};
$("shortcuts").onclick = () => modal("Keyboard shortcuts",
  list({"Previous / next step":"← / →", "First / last step":"Home / End", "Search steps":"/",
    "Go to step":"G", "Manuals":"M", "Shortcuts":"?", "Close panel":"Esc"}));
$("close").onclick = () => $("dialog").close();
$("dialog").onclick = e => {
  if (e.target === $("dialog")) $("dialog").close();
};
$("dialog").onclose = () => $("dialogBody").replaceChildren();

document.addEventListener("keydown", e => {
  if (e.ctrlKey || e.altKey || e.metaKey || $("dialog").open) return;
  if (e.key === "Escape") panels();
  if (e.target.matches("input,select,textarea") || !data?.steps.length) return;
  const shortcuts = {
    ArrowLeft:() => move(-1), ArrowRight:() => move(1),
    Home:() => go(filtered[0]), End:() => go(filtered.at(-1)),
    "/":() => {if (matchMedia("(max-width: 760px)").matches) panels("steps"); $("search").focus();},
    g:() => $("jump").focus(), m:() => manuals(), "?":() => $("shortcuts").click()
  };
  if (Object.hasOwn(shortcuts, e.key)) {
    e.preventDefault();
    shortcuts[e.key]();
  }
});

document.addEventListener("input", e => {
  if (["find", "added"].includes(e.target.id)) filterContext();
});

document.addEventListener("click", async e => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.view) showTab(b.dataset.view);
  if (b.dataset.doc) manuals(b.dataset.doc);
  if (b.classList.contains("expand")) {
    const expanded = b.previousElementSibling.classList.toggle("expanded");
    b.innerHTML = (expanded ? "Show less " : "Show more ") + icon("down");
  }
  if (b.dataset.picture) {
    modal(b.textContent, `<img id="large" src="${esc(file(b.dataset.picture))}" alt="${esc(b.textContent)}">`, "lightbox");
    $("large").onclick = e => e.target.classList.toggle("zoomed");
  }
  if (b.classList.contains("copy")) {
    await navigator.clipboard.writeText(b.nextElementSibling.textContent);
    b.innerHTML = icon("check");
    setTimeout(() => b.innerHTML = icon("copy"), 1200);
  }
  if (b.dataset.anchor) {
    const anchor = b.dataset.anchor;
    b.closest(".markdown").querySelector(`[data-section="${anchor}"]`)?.scrollIntoView();
  }
  if (b.id === "toggleAll") {
    const open = b.textContent === "Expand all";
    $("contextItems").querySelectorAll(".card:not([hidden])").forEach(el => el.open = open);
    b.textContent = open ? "Collapse all" : "Expand all";
  }
});

async function start() {
  runs = await get("/api/runs");
  if (!runs.length) {
    $("content").innerHTML = empty("No recorded runs found. Place an extracted recording in outputs/runs/ and refresh.");
    return;
  }
  const params = new URLSearchParams(location.hash.slice(1));
  for (const r of runs) {
    $("run").add(new Option(`${task(r)} · ${date(r)} · ${r.model || ""} — ${r.name}`, r.name));
  }
  if (runs.some(r => r.name === params.get("run"))) $("run").value = params.get("run");
  if (["context","sim","raw"].includes(params.get("view"))) tab = params.get("view");
  await loadRun(Number(params.get("step")));
}
start().catch(err => $("content").innerHTML = empty(err.message));
