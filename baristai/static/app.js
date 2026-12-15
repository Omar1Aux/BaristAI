"use strict";
const $ = (id) => document.getElementById(id);
const fmt = (n, digits = 2) => (n == null ? "—" : n.toFixed(digits));
const channels = [
  ["pressure", "#006f5b"],
  ["temp", "#a7451b"],
];
const picker = $("recording"),
  seek = $("seek"),
  play = $("play");
let catalog,
  live = false,
  source = null,
  version = 0,
  frames = [],
  position = -1;
let refresh,
  stale,
  pendingPaint = false,
  bounds;

function svg(parent, tag, attrs, text) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (text != null) node.textContent = text;
  parent.append(node);
  return node;
}
function trace(parent, samples, key, color, x, y, width = 2.5) {
  let path = "",
    start = true;
  samples.forEach((f, i) => {
    if (f[key] == null) {
      start = true;
      return;
    }
    path +=
      (start ? "M" : "L") + x(f, i).toFixed(2) + " " + y(f[key]).toFixed(2);
    start = false;
  });
  svg(parent, "path", {
    d: path,
    stroke: color,
    fill: "none",
    "stroke-width": width,
    "stroke-dasharray": parent.id === "chart" && key === "temp" ? "7 4" : "none",
    "stroke-linejoin": "round",
  });
}
function spark(id, samples, key) {
  const parent = $(id + "-spark");
  parent.replaceChildren();
  const values = samples.map((f) => f[key]).filter((n) => n != null);
  if (values.length < 2) return;
  const min = Math.min(...values),
    span = Math.max(...values) - min || 1;
  parent.setAttribute("viewBox", "0 0 110 44");
  trace(
    parent,
    samples,
    key,
    "currentColor",
    (_, i) => 2 + (106 * i) / (samples.length - 1),
    (n) => 39 - (34 * (n - min)) / span,
    2,
  );
}
function chart() {
  const canvas = $("chart");
  canvas.replaceChildren();
  bounds = null;
  if (!frames.length) return;
  const width = canvas.clientWidth,
    height = canvas.clientHeight;
  const left = width < 450 ? 33 : 43,
    right = width - left,
    bottom = height - 26,
    top = 14;
  const first = frames[0].time,
    last = frames.at(-1).time;
  const x = (f) =>
    left + ((right - left) * (f.time - first)) / (last - first || 1);
  bounds = { left, right, first, last };
  const text = (cx, cy, label, color, anchor = "middle") =>
    svg(
      canvas,
      "text",
      { x: cx, y: cy, fill: color, "font-size": 12, "text-anchor": anchor },
      label,
    );
  let start;
  frames.forEach((f, i) => {
    if (f.segment_id === 1 && !start) start = f;
    if (start && (f.segment_id !== 1 || i === frames.length - 1)) {
      const end = f.segment_id === 1 ? f : frames[i - 1];
      svg(canvas, "rect", {
        x: x(start),
        y: top,
        width: Math.max(1, x(end) - x(start)),
        height: bottom - top,
        fill: "#eaf5e9",
      });
      start = null;
    }
  });
  for (let i = 0; i <= 4; i++) {
    const y = bottom - (i * (bottom - top)) / 4;
    svg(canvas, "line", {
      x1: left,
      x2: right,
      y1: y,
      y2: y,
      stroke: "#cfdcd6",
      "stroke-dasharray": "3 4",
    });
  }
  const ticks = width < 450 ? 4 : 7;
  for (let i = 0; i <= ticks; i++) {
    const t = first + ((last - first) * i) / ticks;
    text(
      left + ((right - left) * i) / ticks,
      bottom + 20,
      fmt(t, last - first < ticks ? 1 : 0) + "s",
      "#567269",
    );
    if (last === first) break;
  }
  channels.forEach(([key, color], idx) => {
    const values = frames.map((f) => f[key]).filter((v) => v != null);
    const low = idx
      ? Math.min(88, Math.floor(Math.min(...values) - 1))
      : Math.min(0, Math.floor(Math.min(...values)));
    const high = idx
      ? Math.max(96, Math.ceil(Math.max(...values) + 1))
      : Math.max(12, Math.ceil(Math.max(...values)));
    const step = Math.ceil((high - low) / 4);
    const y = (n) => bottom - ((n - low) / (4 * step)) * (bottom - top);
    for (let i = 0; i <= 4; i++) {
      const n = low + i * step;
      text(
        idx ? right + 8 : left - 8,
        y(n) + 4,
        n,
        color,
        idx ? "start" : "end",
      );
    }
    trace(canvas, frames, key, color, x, y);
    const focus = frames[position];
    if (focus && focus[key] != null)
      svg(canvas, "circle", {
        cx: x(focus),
        cy: y(focus[key]),
        r: 4.5,
        stroke: "white",
        "stroke-width": 1.5,
        fill: color,
      });
  });
  if (position >= 0 && position < frames.length - 1) {
    const cx = x(frames[position]);
    svg(canvas, "line", {
      x1: cx,
      x2: cx,
      y1: top,
      y2: bottom,
      stroke: "#57706a",
      "stroke-dasharray": "4 4",
    });
  }
}

function logRows() {
  const rows = $("rows");
  rows.replaceChildren();
  if (!$("data").open) return;
  for (const f of frames.slice(-100).reverse()) {
    const tr = rows.insertRow();
    for (const v of [
      f.seq,
      fmt(f.time),
      f.phase,
      fmt(f.temp),
      fmt(f.pressure),
      fmt(f.brew_seconds),
    ])
      tr.insertCell().textContent = v;
  }
}
function render() {
  pendingPaint = false;
  const f = frames[position],
    r = f?.result;
  $("temp-label").textContent = r ? "Mean temperature" : "Temperature";
  $("pressure-label").textContent = r ? "Mean pressure" : "Pressure";
  for (const [key, value] of [
    ["temp", r ? r.temp_avg : f?.temp],
    ["pressure", r ? r.pressure_avg : f?.pressure],
    [
      "duration",
      r ? r.duration : f?.state === "brewing" ? f.brew_seconds : null,
    ],
  ]) {
    $(key).textContent = fmt(value, key === "duration" ? 1 : 2);
    const badge = $(key + "-badge");
    const flag = r?.checks?.[key] ?? "";
    badge.textContent = r?.score != null ? flag : "";
    badge.className = flag === "In range" ? "" : "warn";
  }
  $("ring").setAttribute("stroke-dasharray", (r?.score ?? 0) + " 100");
  $("points").textContent = r?.score ?? "—";
  $("points").parentElement.parentElement.classList.toggle(
    "review",
    !!r && r.score !== 100,
  );
  const inactive = f?.state === "non_brew",
    brewing = f?.state === "brewing";
  const label = r?.label ?? (inactive ? "No extraction" : brewing ? "Brewing" : "Waiting for brew");
  if ($("label").textContent !== label) $("label").textContent = label;
  $("details").textContent = r
    ? r.feedback.join(" ")
    : inactive
      ? "No brewing phase was detected in this recording."
      : brewing
        ? "Scoring starts when the brewing phase ends."
        : "Measurements are scored only after a brew.";
  $("phase").textContent = f ? f.phase + " · Sample " + f.seq : "No samples";
  $("elapsed").textContent = f ? fmt(f.time, 1) + " s elapsed" : "—";
  $("count").textContent =
    frames.length > 100
      ? "Last 100 of " + frames.length
      : frames.length + " samples";
  seek.max = Math.max(0, frames.length - 1);
  seek.value = Math.max(0, position);
  seek.disabled = frames.length < 2;
  seek.setAttribute("aria-valuetext", f ? describe(f) : "No samples");
  const samples = frames.slice(0, position + 1);
  spark("temp", samples, "temp");
  spark("pressure", samples, "pressure");
  spark("duration", samples, "brew_seconds");
  logRows();
  chart();
}
function describe(f) {
  return (
    fmt(f.time, 2) +
    "s · " +
    f.phase +
    " · " +
    fmt(f.pressure) +
    " bar · " +
    fmt(f.temp) +
    " °C"
  );
}
function stop() {
  version++;
  clearTimeout(refresh);
  clearTimeout(stale);
  if (source) source.close();
  source = null;
  $("tooltip").hidden = true;
  $("speed").disabled = false;
}
function clear() {
  stop();
  frames = [];
  position = -1;
  $("error").hidden = true;
  $("status").textContent = "Ready";
  play.textContent = live ? "Connect" : "▶  Replay";
  play.disabled = !picker.value;
  render();
}
function fail(message) {
  stop();
  $("error").textContent = message;
  $("error").hidden = false;
  $("status").textContent = "Offline";
  play.textContent = live ? "Reconnect" : "▶  Replay";
}
async function request(path) {
  const res = await fetch(path, { cache: "no-store" });
  if (!res.ok)
    throw new Error(
      "Cannot load telemetry. Check the local server and try again.",
    );
  return res.json();
}
async function overview() {
  clear();
  if (live) {
    connect();
    return;
  }
  const ticket = version;
  play.disabled = true;
  try {
    const rows = await request("/api/process/" + picker.value + "/timeseries");
    if (version !== ticket) return;
    frames = rows;
    position = frames.length - 1;
    $("status").textContent = "Full recording";
    play.disabled = false;
    render();
  } catch (err) {
    if (version === ticket) fail(err.message);
  }
}
function connect() {
  if (!picker.value) return;
  stop();
  const ticket = version;
  const after = frames[position]?.seq ?? 0;
  if (frames[position]?.final) {
    frames = [];
    position = -1;
  } else frames.length = position + 1;
  const cursor = frames.length ? after : 0;
  $("error").hidden = true;
  $("status").textContent = "Connecting";
  play.textContent = "Ⅱ  Pause";
  $("speed").disabled = true;
  render();
  const url = live
    ? "/api/live/" + picker.value + "/stream?"
    : "/api/process/" +
      picker.value +
      "/stream?speed=" +
      $("speed").value.slice(0, -1) +
      "&";
  source = new EventSource(url + "after=" + cursor);
  source.onmessage = (event) => {
    if (version !== ticket) return;
    const frame = JSON.parse(event.data);
    if (frame.seq !== frames.length + 1) {
      fail("Sequence gap. Reopen this session to reload its readings.");
      return;
    }
    frames.push(frame);
    position = frames.length - 1;
    const streamingStatus = live ? "Receiving" : "Replaying";
    if ($("status").textContent !== streamingStatus) $("status").textContent = streamingStatus;
    if (live) {
      clearTimeout(stale);
      stale = setTimeout(() => {
        $("status").textContent = "No recent data";
      }, 6000);
    }
    if (!pendingPaint) {
      pendingPaint = true;
      requestAnimationFrame(render);
    }
    if (frame.final) {
      stop();
      $("status").textContent = "Complete";
      play.textContent = live ? "Reload" : "▶  Replay";
    }
  };
  source.onerror = () => {
    if (version !== ticket) return;
    if (source.readyState === EventSource.CLOSED)
      fail("Stream unavailable. Reopen the session or try again.");
    else {
      clearTimeout(stale);
      $("status").textContent = "Reconnecting";
    }
  };
}
function pause() {
  stop();
  $("status").textContent = "Paused";
  play.textContent = "▶  Resume";
}
async function sessions() {
  const ticket = version;
  try {
    const data = await request("/api/live/sessions");
    if (ticket !== version) return;
    picker.replaceChildren(
      ...data.sessions.map(
        (s) =>
          new Option(
            s.machine + " / " + s.session,
            s.machine + "/" + s.session,
          ),
      ),
    );
    if (picker.value) overview();
    else {
      $("status").textContent = "Listening";
      $("details").textContent =
        "No sessions yet. Send a reading to start a local session.";
      refresh = setTimeout(sessions, 2500);
    }
  } catch (err) {
    if (ticket === version) fail(err.message);
  }
}
function mode(useLive) {
  if (useLive && !catalog.capture) {
    $("help").showModal();
    return;
  }
  live = useLive;
  picker.replaceChildren();
  clear();
  $("library").setAttribute("aria-pressed", String(!live));
  if (catalog.capture) $("live").setAttribute("aria-pressed", String(live));
  $("speed").hidden = live;
  $("source").textContent = live
    ? "Local capture"
    : catalog.source === "demo"
      ? "Synthetic demo"
      : "Local recording";
  if (live) {
    sessions();
    return;
  }
  picker.replaceChildren(
    ...catalog.process_ids.map(
      (id) =>
        new Option(
          catalog.names[id] ? id + " · " + catalog.names[id] : "Process " + id,
          id,
        ),
    ),
  );
  overview();
}
picker.onchange = overview;
play.onclick = () => (source ? pause() : connect());
$("reset").onclick = () => (live ? mode(true) : overview());
$("guide").onclick = () => $("help").showModal();
$("library").onclick = () => mode(false);
$("live").onclick = () => mode(true);
$("data").ontoggle = logRows;
seek.oninput = () => {
  if (!frames.length) return;
  pause();
  position = Number(seek.value);
  if (frames[position].final) play.textContent = live ? "Reload" : "▶  Replay";
  render();
};
$("chart").onpointermove = (event) => {
  if (!bounds) return;
  const { left, right, first, last } = bounds;
  const x = event.clientX - $("chart").getBoundingClientRect().left;
  const time = first + ((last - first) * (x - left)) / (right - left);
  const nearest = frames.reduce((a, b) =>
    Math.abs(a.time - time) < Math.abs(b.time - time) ? a : b,
  );
  $("tooltip").textContent = describe(nearest);
  $("tooltip").hidden = false;
};
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") $("tooltip").hidden = true;
});
$("chart").onpointerleave = () => {
  $("tooltip").hidden = true;
};
new ResizeObserver(chart).observe($("chart"));
window.addEventListener("pagehide", () => { if (source) pause(); else stop(); });
$("library").disabled = $("live").disabled = $("reset").disabled = true;
request("/api/process_ids")
  .then((data) => {
    catalog = data;
    $("library").disabled = $("live").disabled = $("reset").disabled = false;
    if (!data.capture) {
      $("live").textContent = "Live setup";
      $("live").removeAttribute("aria-pressed");
      $("live").setAttribute("aria-haspopup", "dialog");
    }
    mode(false);
  })
  .catch((err) => fail(err.message));
