// errorgeopy slides. Everything measured comes from the server (docs/slides.py),
// which asks the library; this file only draws, formats and navigates.
"use strict";

const PALETTE = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#7f6a3a", "#555555"];
const CLUSTER_PALETTE = ["#0d6b6b", "#c2410c", "#7c3aed", "#b45309", "#2563eb", "#be185d", "#4d7c0f", "#475569"];
const PRECISIONS = ["point", "interpolated", "street", "locality", "region", "unknown"];
const PRECISION_SHADES = ["#0b4f4f", "#2f7f7a", "#6aa9a0", "#a9cfc6", "#d9e8e3", "#cfcac0"];

const state = { config: null, colours: {}, params: new URLSearchParams(location.search), batch: null, batchPromise: null };
const slides = Array.from(document.querySelectorAll(".slide"));
let current = 0;

// ---------------------------------------------------------------- utilities

function esc(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}
function py(text) {
  return '"' + String(text).replace(/\\/g, "\\\\").replace(/"/g, '\\"') + '"';
}
function metres(m) {
  if (m === null || m === undefined) return "n/a";
  if (m < 1000) return `${Math.round(m)} m`;
  if (m < 100000) return `${(m / 1000).toFixed(1)} km`;
  return `${Math.round(m / 1000).toLocaleString("en")} km`;
}
function share(x, places = 2) {
  return x === null || x === undefined ? "n/a" : Number(x).toFixed(places);
}
function signed(x, places = 2) {
  if (x === null || x === undefined) return "n/a";
  const s = Number(x).toFixed(places);
  return x > 0 ? `+${s}` : s;
}
function colour(provider) {
  if (!(provider in state.colours)) state.colours[provider] = PALETTE[Object.keys(state.colours).length % PALETTE.length];
  return state.colours[provider];
}
function dot(provider) {
  return `<span class="dot" style="background:${colour(provider)}"></span>`;
}
function pyNone(x) {
  return x === null || x === undefined ? "None" : x;
}
// Light highlighting for the Python snippets: comments and strings.
function highlight(code) {
  return code.split("\n").map((line) => {
    let out = "", i = 0, inStr = null;
    while (i < line.length) {
      const ch = line[i];
      if (!inStr && ch === "#") { out += `<span class="c">${esc(line.slice(i))}</span>`; i = line.length; break; }
      if (!inStr && (ch === '"' || ch === "'")) {
        let j = i + 1;
        while (j < line.length && line[j] !== ch) j += line[j] === "\\" ? 2 : 1;
        out += `<span class="s">${esc(line.slice(i, j + 1))}</span>`; i = j + 1; continue;
      }
      out += esc(ch); i++;
    }
    return out;
  }).join("\n");
}
function setCode(el, code) { el.innerHTML = highlight(code); }
function comment(code, note) {
  const pad = Math.max(2, 34 - code.length);
  return `${code}${" ".repeat(pad)}# ${note}`;
}

async function getJSON(path, params = {}) {
  const url = new URL(path, location.href);
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null) url.searchParams.set(k, v);
  const response = await fetch(url);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || response.statusText);
  return body;
}

function status(slide, text, kind = "") {
  const el = slide.querySelector(".status");
  if (!el) return;
  el.textContent = text || "";
  el.className = "status " + kind;
}
function warnings(slide, list) {
  slide.querySelectorAll(".note").forEach((n) => n.remove());
  if (list && list.length) {
    const note = document.createElement("div");
    note.className = "note";
    note.textContent = "Skipped: " + list.join("; ");
    slide.querySelector(".status").after(note);
  }
}
function responsesLine(p) {
  if (!p.asked) return "";
  const parts = [`${p.answered.length} of ${p.asked.length} providers answered`];
  if (p.no_match.length) parts.push(`no match: ${p.no_match.join(", ")}`);
  if (p.failed.length) parts.push(`failed: ${p.failed.join(", ")}`);
  return parts.join("; ");
}
function stats(slide, cards) {
  slide.querySelector(".stats").innerHTML = cards.map(([value, label, wide]) =>
    `<div class="stat${wide ? " wide" : ""}"><b>${value}</b><span>${label}</span></div>`).join("");
}
function debounce(fn, ms) {
  let t = null;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}
// A log-scale slider: 0..100 maps to lo..hi metres.
function logSlider(input, output, lo, hi, value, onChange) {
  const toMetres = (v) => Math.round(lo * Math.pow(hi / lo, v / 100));
  const toValue = (m) => Math.round(100 * Math.log(m / lo) / Math.log(hi / lo));
  let exact = value; // the starting value, until the slider moves
  input.value = toValue(value);
  output.textContent = metres(value);
  const fire = debounce(() => onChange(toMetres(input.value)), 200);
  input.addEventListener("input", () => { exact = null; output.textContent = metres(toMetres(input.value)); fire(); });
  return () => exact ?? toMetres(input.value);
}

// ---------------------------------------------------------------- maps

function makeMap(slide) {
  const el = slide.querySelector(".map");
  const map = L.map(el, { worldCopyJump: true }).setView([0, 0], 2);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);
  const layer = L.featureGroup().addTo(map);
  return { map, layer };
}
function latlng(feature) {
  const [lon, lat] = feature.geometry.coordinates;
  return [lat, lon];
}
function tip(p) {
  const extra = [];
  if (p.precision) extra.push(p.precision);
  if (p.rank !== undefined) extra.push(`rank ${p.rank}`);
  return `<b>${esc(p.provider)}</b> ${esc(extra.join(", "))}<br>${esc(p.address)}`;
}
function drawPoint(layer, feature, opts = {}) {
  const p = feature.properties;
  return L.circleMarker(latlng(feature), {
    radius: opts.radius ?? 7,
    color: "#fff",
    weight: 1.5,
    fillColor: opts.fill ?? colour(p.provider),
    fillOpacity: opts.opacity ?? 0.95,
    opacity: opts.opacity ?? 1,
  }).bindTooltip(tip(p)).addTo(layer);
}
function ring(layer, feature, radius, opts = {}) {
  return L.circleMarker(latlng(feature), { radius, color: opts.color ?? "#1b1f24", weight: opts.weight ?? 2.2, fill: false, dashArray: opts.dash, interactive: false }).addTo(layer);
}
function drawShape(layer, geometry, style) {
  if (!geometry || geometry.too_large) return null;
  return L.geoJSON(geometry, { style: { fill: true, fillOpacity: 0.05, weight: 1.6, ...style }, interactive: false }).addTo(layer);
}
function fit(m, padding = 40) {
  const bounds = m.layer.getBounds();
  if (!bounds.isValid()) return;
  if (bounds.getNorthEast().equals(bounds.getSouthWest())) m.map.setView(bounds.getCenter(), 16);
  else m.map.fitBounds(bounds, { padding: [padding, padding], maxZoom: 17 });
}

// ---------------------------------------------------------------- slides

const handlers = {};

function queryForm(slide, key, run) {
  const form = slide.querySelector("form.query");
  const input = form.querySelector("input[name=q]");
  input.value = state.params.get(key) || state.config.defaults[key];
  form.addEventListener("submit", (e) => { e.preventDefault(); run(input.value.trim()); });
  const chips = slide.querySelector(".chips");
  if (chips) {
    chips.innerHTML = chips.dataset.suggest.split("|").map((s) => `<button type="button">${esc(s)}</button>`).join("");
    chips.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => { input.value = b.textContent; run(b.textContent); }));
  }
  return input;
}

async function geocode(slide, q, extra = {}) {
  status(slide, `Asking ${state.config.providers.map((p) => p.name).join(", ")} about "${q}"…`, "busy");
  slide.querySelectorAll("form button").forEach((b) => (b.disabled = true));
  try {
    const data = await getJSON("/api/slides/geocode", { q, ...extra });
    status(slide, responsesLine(data));
    warnings(slide, data.warnings);
    return data;
  } catch (err) {
    status(slide, String(err.message || err), "error");
    return null;
  } finally {
    slide.querySelectorAll("form button").forEach((b) => (b.disabled = false));
  }
}

function candidateTable(data, opts = {}) {
  const rows = data.candidates.features.map((f) => {
    const p = f.properties;
    const marks = [];
    if (p.index === data.medoid) marks.push('<span class="badge accent">medoid</span>');
    return `<tr class="${opts.dim && opts.dim(p) ? "dim" : ""}"><td>${dot(p.provider)}${esc(p.provider)}</td><td class="num">${p.rank}</td><td>${esc(p.precision)}</td><td class="num">${p.confidence === null ? "–" : share(p.confidence)}</td><td class="num">${metres(p.medoid_distance)}</td><td>${esc(p.address)}${marks.join("")}</td></tr>`;
  }).join("");
  return `<table><thead><tr><th>provider</th><th class="num">rank</th><th>precision</th><th class="num">confidence</th><th class="num">to medoid</th><th>address</th></tr></thead><tbody>${rows}</tbody></table>`;
}

// 4. One query ------------------------------------------------------------
handlers.basic = (slide) => {
  const m = makeMap(slide);
  const run = async (q) => {
    const data = await geocode(slide, q);
    if (!data) return;
    m.layer.clearLayers();
    data.candidates.features.forEach((f) => drawPoint(m.layer, f));
    fit(m);
    slide.querySelector(".table").innerHTML = candidateTable(data);
    stats(slide, [
      [data.candidates.features.length, "candidates"],
      [`${data.answered ? data.answered.length : "?"}/${data.asked ? data.asked.length : "?"}`, "providers answered"],
      [metres(data.mbc_radius), "spread (bounding radius)"],
    ]);
    const first = data.candidates.features.find((f) => f.properties.rank === 0);
    setCode(slide.querySelector(".code"), [
      state.config.pool_code,
      "",
      `result = pool.geocode(${py(q)})`,
      comment("len(result)", `${data.candidates.features.length} candidates`),
      comment("result.providers", JSON.stringify(data.providers ?? [])),
      "for c in result:",
      "    print(c.provider, c.rank, c.precision, c.address)",
      first ? comment("result[0].point", `${first.geometry.coordinates[1].toFixed(5)}, ${first.geometry.coordinates[0].toFixed(5)}`) : "",
    ].join("\n").trim());
  };
  const input = queryForm(slide, "basic", run);
  return { enter: () => run(input.value), map: m.map };
};

// 5. Where is it, really? -----------------------------------------------
handlers.where = (slide) => {
  const m = makeMap(slide);
  let q = null, data = null, fitted = null;
  slide.querySelector(".legend").innerHTML = [
    '<span><svg class="sym" viewBox="0 0 20 20"><circle cx="10" cy="10" r="7" fill="none" stroke="#1b1f24" stroke-width="2.2"/></svg>medoid</span>',
    '<span><svg class="sym" viewBox="0 0 20 20"><circle cx="10" cy="10" r="8" fill="none" stroke="#c2410c" stroke-width="2" stroke-dasharray="3 2"/></svg>central (nearest the centroid)</span>',
    '<span><b class="sym" style="text-align:center">+</b>centroid</span>',
    '<span><svg class="sym" viewBox="0 0 20 20"><circle cx="10" cy="10" r="8" fill="none" stroke="#0d6b6b" stroke-width="1.6" stroke-dasharray="4 3"/></svg>minimum bounding circle</span>',
    '<span><svg class="sym" viewBox="0 0 20 20"><circle cx="10" cy="10" r="8" fill="#0d6b6b" fill-opacity=".15" stroke="#0d6b6b"/></svg><i>d</i> about the medoid</span>',
    '<span>hollow: further than <i>d</i> from the medoid</span>',
  ].join("");
  const draw = () => {
    m.layer.clearLayers();
    const feats = data.candidates.features;
    drawShape(m.layer, data.mbc, { color: "#0d6b6b", dashArray: "6 5", fillOpacity: 0.03 });
    if (data.medoid !== null) {
      L.circle(latlng(feats[data.medoid]), { radius: data.distance, color: "#0d6b6b", weight: 1, fillOpacity: 0.12, interactive: false }).addTo(m.layer);
    }
    feats.forEach((f) => {
      const p = f.properties;
      if (p.within) drawPoint(m.layer, f);
      else L.circleMarker(latlng(f), { radius: 6, color: colour(p.provider), weight: 2.5, fill: true, fillColor: "#fff", fillOpacity: 0.9 }).bindTooltip(tip(p)).addTo(m.layer);
    });
    if (data.medoid !== null) ring(m.layer, feats[data.medoid], 12);
    if (data.central !== null) ring(m.layer, feats[data.central], 16, { color: "#c2410c", weight: 2, dash: "4 3" });
    if (data.centroid) L.marker([data.centroid[1], data.centroid[0]], { icon: L.divIcon({ className: "centroid-icon", html: "+", iconSize: [18, 18] }), interactive: false }).addTo(m.layer);
    if (fitted !== q) { fit(m); fitted = q; }
    const medoid = data.medoid === null ? null : feats[data.medoid].properties;
    const central = data.central === null ? null : feats[data.central].properties;
    const same = data.medoid === data.central;
    stats(slide, [
      [share(data.agreement), `agreement(${Math.round(data.distance)})`],
      [metres(data.mbc_radius), "bounding radius"],
      [data.candidates.features.length, "candidates"],
      [medoid ? `${dot(medoid.provider)}${esc(medoid.address)}` : "n/a", `medoid, from ${medoid ? esc(medoid.provider) : "nobody"}`, true],
      [central ? (same ? "the same answer as the medoid" : `${dot(central.provider)}${esc(central.address)}`) : "n/a", same ? "central" : `central, from ${esc(central.provider)}: ${metres(central.medoid_distance)} from the medoid`, true],
    ]);
    if (data.mbc && data.mbc.too_large) warnings(slide, [`the bounding circle (${metres(data.mbc.too_large)}) is too large to draw`]);
    setCode(slide.querySelector(".code"), [
      `result = pool.geocode(${py(q)})`,
      comment("result.medoid.provider", medoid ? py(medoid.provider) : "None"),
      comment("result.central.provider", central ? py(central.provider) : "None"),
      comment("result.mbc_radius", `${pyNone(data.mbc_radius)} (metres)`),
      "result.mbc  # the circle, a shapely Polygon",
      comment(`result.agreement(${Math.round(data.distance)})`, share(data.agreement, 3)),
    ].join("\n"));
  };
  const getD = logSlider(slide.querySelector("#where-d"), slide.querySelector(".slider output"), 10, 100000, state.config.defaults.distance, async (d) => {
    if (!q) return;
    const fresh = await geocode(slide, q, { distance: d });
    if (fresh) { data = fresh; draw(); }
  });
  const run = async (query) => {
    q = query;
    const fresh = await geocode(slide, q, { distance: getD() });
    if (fresh) { data = fresh; draw(); }
  };
  const input = queryForm(slide, "where", run);
  return { enter: () => run(input.value), map: m.map };
};

// 6. Views ----------------------------------------------------------------
handlers.views = (slide) => {
  const m = makeMap(slide);
  let q = null, view = "all";
  const distance = state.config.defaults.distance;
  const render = (data) => {
    m.layer.clearLayers();
    drawShape(m.layer, data.mbc, { color: "#0d6b6b", dashArray: "6 5", fillOpacity: 0.03 });
    data.candidates.features.forEach((f) => drawPoint(m.layer, f));
    if (data.medoid !== null) ring(m.layer, data.candidates.features[data.medoid], 12);
    fit(m);
    const rows = data.views.map((v) => `<tr class="pick${v.key === view ? " selected" : ""}" data-key="${v.key}">
      <td>${esc(v.label)}</td><td><code>${esc(v.expr)}</code></td><td class="num">${v.candidates}</td><td class="num">${v.providers.length}</td>
      <td class="num">${metres(v.mbc_radius)}</td><td class="num">${share(v.agreement)}</td><td class="num">${share(v.contradiction)}</td>
      <td class="addr" title="${v.medoid ? esc(v.medoid.address) : ""}">${v.medoid ? dot(v.medoid.provider) + esc(v.medoid.address) : "–"}</td></tr>`).join("");
    const table = slide.querySelector(".table");
    table.innerHTML = `<table><thead><tr><th>view</th><th>Python</th><th class="num">n</th><th class="num">providers</th><th class="num">bounding radius</th><th class="num">agreement(${distance})</th><th class="num">contradiction</th><th>medoid</th></tr></thead><tbody>${rows}</tbody></table>`;
    table.querySelectorAll("tr.pick").forEach((tr) => tr.addEventListener("click", () => { view = tr.dataset.key; run(q); }));
    const row = data.views.find((v) => v.key === view);
    const expr = row.expr;
    setCode(slide.querySelector(".code"), [
      `result = pool.geocode(${py(q)})`,
      `view = ${expr}`,
      comment("len(view), len(view.providers)", `${row.candidates}, ${row.providers.length}`),
      comment("view.mbc_radius", `${pyNone(row.mbc_radius)} (metres)`),
      comment(`view.agreement(${distance})`, share(row.agreement, 3)),
      comment("view.contradiction()", share(row.contradiction, 3)),
      comment("view.medoid.address", row.medoid ? py(row.medoid.address).slice(0, 48) : "None"),
    ].join("\n"));
  };
  const run = async (query) => {
    q = query;
    const data = await geocode(slide, q, { view, distance });
    if (data) render(data);
  };
  const input = queryForm(slide, "views", run);
  return { enter: () => run(input.value), map: m.map };
};

// 7. Clusters ---------------------------------------------------------------
handlers.clusters = (slide) => {
  const m = makeMap(slide);
  let q = null, fitted = null;
  const clusterColour = (label) => (label < 0 ? "#999" : CLUSTER_PALETTE[label % CLUSTER_PALETTE.length]);
  const render = (data) => {
    m.layer.clearLayers();
    data.candidates.features.forEach((f) => drawPoint(m.layer, f, { fill: clusterColour(f.properties.cluster) }));
    data.clusters.forEach((c) => {
      const f = data.candidates.features[c.medoid];
      ring(m.layer, f, 12, { color: clusterColour(c.label), weight: 3 });
    });
    if (fitted !== q) { fit(m); fitted = q; }
    stats(slide, [
      [data.clusters.length, "clusters"],
      [share(data.cluster_entropy), "cluster entropy (0 together, 1 apart)"],
      [metres(data.mbc_radius), "bounding radius"],
    ]);
    slide.querySelector(".list").innerHTML = `<table><thead><tr><th>cluster</th><th class="num">size</th><th>providers</th><th>medoid</th></tr></thead><tbody>${data.clusters.map((c) =>
      `<tr><td><span class="dot" style="background:${clusterColour(c.label)}"></span>${c.label}</td><td class="num">${c.size}</td><td>${c.providers.map((p) => `<span style="white-space:nowrap">${dot(p)}${esc(p)}</span>`).join(" ")}</td><td>${esc(c.address)} <span class="muted">(${esc(c.precision)})</span></td></tr>`).join("")}</tbody></table>`;
    setCode(slide.querySelector(".code"), [
      `result = pool.geocode(${py(q)})`,
      `clusters = result.clusters(epsilon=${Math.round(data.epsilon)})`,
      comment("len(clusters)", String(data.clusters.length)),
      comment("[c.providers for c in clusters][0]", JSON.stringify(data.clusters[0] ? data.clusters[0].providers : [])),
      "clusters.medoids  # one representative answer per cluster",
      comment("result.cluster_entropy()", share(data.cluster_entropy, 3)),
    ].join("\n"));
  };
  const getE = logSlider(slide.querySelector("#clusters-e"), slide.querySelector(".slider output"), 100, 500000, state.config.defaults.epsilon, async (e) => {
    if (!q) return;
    const data = await geocode(slide, q, { epsilon: e });
    if (data) render(data);
  });
  const run = async (query) => {
    q = query;
    const data = await geocode(slide, q, { epsilon: getE() });
    if (data) render(data);
  };
  const input = queryForm(slide, "clusters", run);
  return { enter: () => run(input.value), map: m.map };
};

// 8. Who disagrees -----------------------------------------------------------
handlers.dissent = (slide) => {
  const m = makeMap(slide);
  const distance = 1000;
  const render = (q, data) => {
    const first = data.first;
    m.layer.clearLayers();
    const firsts = new Set(first.indices);
    data.candidates.features.forEach((f) => {
      const p = f.properties;
      if (!firsts.has(p.index)) drawPoint(m.layer, f, { radius: 4, opacity: 0.35 });
    });
    data.candidates.features.forEach((f) => {
      const p = f.properties;
      if (firsts.has(p.index)) {
        drawPoint(m.layer, f, { radius: 9 });
        if (p.provider === first.odd_one_out) ring(m.layer, f, 15, { color: "#9a3412", weight: 3 });
      }
    });
    fit(m);
    const pct = data.response_rate === null ? "n/a" : `${Math.round(data.response_rate * 100)}%`;
    stats(slide, [
      [share(first.contradiction), "contradiction (first choices)"],
      [first.odd_one_out ? `${dot(first.odd_one_out)}${esc(first.odd_one_out)}` : "none", "odd one out"],
      [pct, "response rate"],
      [responsesLine(data) || "n/a", "who answered (asked, no match, failed)", true],
    ]);
    const rows = first.dissent.map((d) => `<tr class="${d.provider === first.odd_one_out ? "flagged" : ""}"><td>${dot(d.provider)}${esc(d.provider)}${d.provider === first.odd_one_out ? '<span class="badge warn">odd one out</span>' : ""}</td>
      <td class="num">${metres(d.mbc_shrink)}</td><td class="num">${signed(d.agreement_gain)}</td><td class="num">${signed(d.contradiction_drop)}</td></tr>`).join("");
    const lost = [...(data.no_match || []).map((p) => `<tr class="dim"><td>${dot(p)}${esc(p)} <span class="badge">no match</span></td><td colspan="3"></td></tr>`),
      ...(data.failed || []).map((p) => `<tr class="dim"><td>${dot(p)}${esc(p)} <span class="badge warn">failed</span></td><td colspan="3"></td></tr>`)].join("");
    slide.querySelector(".table").innerHTML = `<table><thead><tr><th>left out</th><th class="num">circle shrinks by</th><th class="num">agreement(${distance}) gain</th><th class="num">contradiction drop</th></tr></thead><tbody>${rows}${lost}</tbody></table>
      <p class="small muted" style="margin:.5em .7em">A positive value means the other providers agree more closely without this one. Large markers are first choices; faint markers are the other answers.</p>`;
    setCode(slide.querySelector(".code"), [
      `result = pool.geocode(${py(q)})`,
      "first = result.first_choices()  # one vote each",
      comment("first.contradiction()", share(first.contradiction, 3)),
      comment("first.odd_one_out()", first.odd_one_out ? py(first.odd_one_out) : "None"),
      "first.dissent()  # {provider: Dissent(mbc_shrink, agreement_gain, ...)}",
      comment("result.asked", JSON.stringify(data.asked)),
      comment("result.no_match, result.failed", `${JSON.stringify(data.no_match)}, ${JSON.stringify(data.failed)}`),
      comment("result.response_rate", share(data.response_rate, 3)),
    ].join("\n"));
  };
  const run = async (q) => {
    const data = await geocode(slide, q, { distance });
    if (data) render(q, data);
  };
  const input = queryForm(slide, "dissent", run);
  return { enter: () => run(input.value), map: m.map };
};

// 9. Reverse -----------------------------------------------------------------
handlers.reverse = (slide) => {
  const m = makeMap(slide);
  const form = slide.querySelector("form.query");
  const point = form.querySelector("input[name=point]");
  const expect = form.querySelector("input[name=expect]");
  const start = state.params.get("reverse");
  point.value = start || state.config.defaults.reverse.join(", ");
  expect.value = state.params.get("expect") ?? state.config.defaults.expect;
  let fitted = null;
  const run = async () => {
    const parts = point.value.split(",").map((s) => Number(s.trim()));
    if (parts.length !== 2 || parts.some((n) => !Number.isFinite(n))) { status(slide, "Give the point as latitude, longitude", "error"); return; }
    const [lat, lon] = parts;
    status(slide, `Asking ${state.config.providers.map((p) => p.name).join(", ")} what is at ${lat}, ${lon}…`, "busy");
    let data;
    try {
      data = await getJSON("/api/slides/reverse", { lat, lon, expect: expect.value });
    } catch (err) { status(slide, String(err.message || err), "error"); return; }
    status(slide, responsesLine(data));
    warnings(slide, data.warnings);
    m.layer.clearLayers();
    const feats = data.candidates.features;
    L.circleMarker([lat, lon], { radius: 5, color: "#1b1f24", weight: 2, fillColor: "#1b1f24", fillOpacity: 1 }).bindTooltip("the point asked about").addTo(m.layer);
    feats.forEach((f) => {
      L.polyline([[lat, lon], latlng(f)], { color: colour(f.properties.provider), weight: 1.5, opacity: 0.7, dashArray: "3 3", interactive: false }).addTo(m.layer);
      drawPoint(m.layer, f, { radius: 8 });
    });
    if (data.consensus !== null) ring(m.layer, feats[data.consensus], 13);
    const key = point.value;
    if (fitted !== key) { fit(m, 60); fitted = key; }
    const cons = data.consensus === null ? null : feats[data.consensus].properties;
    const near = data.nearest === null ? null : feats[data.nearest].properties;
    stats(slide, [
      [share(data.similarity), "similarity (mean pairwise)"],
      [data.distinct, "wordings left after dedupe()"],
      [near ? `${dot(near.provider)}${esc(near.provider)}` : "n/a", "nearest (moved least)"],
      [cons ? `${dot(cons.provider)}${esc(cons.address)}` : "n/a", "consensus: the most typical wording", true],
      [data.common_tokens.length ? esc(data.common_tokens.join(" · ")) : "none", "words every answer shares", true],
    ]);
    slide.querySelector(".table").innerHTML = `<table><thead><tr><th>provider</th><th>address</th><th class="num">moved</th><th>like the consensus</th></tr></thead><tbody>${feats.map((f) => {
      const p = f.properties;
      return `<tr><td>${dot(p.provider)}${esc(p.provider)}</td><td>${esc(p.address)}${p.consensus ? '<span class="badge accent">consensus</span>' : ""}</td><td class="num">${metres(p.displacement)}</td>
        <td><div class="bar-cell"><div class="track"><div class="fill" style="width:${Math.round(p.similarity * 100)}%"></div></div>${share(p.similarity)}</div></td></tr>`;
    }).join("")}</tbody></table>`;
    slide.querySelector(".extract").innerHTML = data.expect.trim()
      ? `<table><thead><tr><th>against "${esc(data.expect)}"</th><th class="num">score</th></tr></thead><tbody>${data.extract.map((e) =>
        `<tr><td>${dot(e.provider)}${esc(e.address)}</td><td class="num">${Math.round(e.score)}</td></tr>`).join("")}</tbody></table>`
      : '<p class="small muted" style="margin:.5em">Type an expected address to rank the answers against it.</p>';
    setCode(slide.querySelector(".code"), [
      `result = pool.reverse((${lat}, ${lon}))`,
      comment("result.consensus.provider", cons ? py(cons.provider) : "None"),
      comment("result.similarity()", share(data.similarity, 3)),
      comment("result.nearest.provider", near ? py(near.provider) : "None"),
      `result.extract(${py(data.expect)})  # [(Candidate, score), ...]`,
      data.extract[0] ? `# best: ${data.extract[0].provider}, ${Math.round(data.extract[0].score)}` : "",
      "result.first_choices().at_least(Precision.STREET).consensus",
      data.street_consensus ? `# ${data.street_consensus.address}` : "# None",
    ].filter(Boolean).join("\n"));
  };
  form.addEventListener("submit", (e) => { e.preventDefault(); run(); });
  m.map.on("click", (e) => { point.value = `${e.latlng.lat.toFixed(6)}, ${e.latlng.wrap().lng.toFixed(6)}`; run(); });
  return { enter: run, map: m.map };
};

// 10. Address parts ------------------------------------------------------------
handlers.parts = (slide) => {
  const run = async (q) => {
    const data = await geocode(slide, q, { view: "first" });
    if (!data) return;
    const feats = data.candidates.features;
    const keys = data.compared_components;
    const head = feats.map((f) => `<th>${dot(f.properties.provider)}${esc(f.properties.provider)}</th>`).join("");
    const body = keys.map((k) => {
      const a = data.component_agreement[k];
      const agreed = k in data.agreed_components;
      return `<tr class="${a === null ? "dim" : ""}"><td><code>${k}</code></td>${feats.map((f) => `<td>${esc(f.properties.components[k] ?? "–")}</td>`).join("")}
        <td><div class="bar-cell"><div class="track"><div class="fill" style="width:${a === null ? 0 : Math.round(a * 100)}%;${agreed ? "" : "background:#b45309"}"></div></div>${a === null ? "n/a" : share(a)}</div></td></tr>`;
    }).join("");
    slide.querySelector(".table").innerHTML = `<table><thead><tr><th>part</th>${head}<th>agreement</th></tr></thead><tbody>${body}</tbody></table>`;
    const agreed = Object.entries(data.agreed_components);
    stats(slide, [
      [agreed.length ? agreed.map(([k, v]) => `<code>${k}</code> ${esc(v)}`).join("<br>") : "nothing", "agreed by every first choice", true],
    ]);
    const shown = Object.entries(data.component_agreement).filter(([, v]) => v !== null).slice(0, 4).map(([k, v]) => `"${k}": ${share(v)}`).join(", ");
    setCode(slide.querySelector(".code"), [
      `first = pool.geocode(${py(q)}).first_choices()`,
      "first.components  # {part: [value per answer]}",
      "first.component_agreement()",
      `# {${shown}, ...}`,
      "first.agreed_components",
      `# ${JSON.stringify(data.agreed_components).slice(0, 70)}`,
    ].join("\n"));
  };
  const input = queryForm(slide, "parts", run);
  return { enter: () => run(input.value) };
};

// 11. Batch ---------------------------------------------------------------------
function runBatch(queries, flags) {
  const n = queries.split("\n").filter((s) => s.trim()).length;
  const batchSlide = document.querySelector('[data-kind="batch"]');
  status(batchSlide, `Geocoding ${n} queries one after another. Nominatim allows one request a second, so a fresh batch takes at least ${n} s; answers already asked for come back at once.`, "busy");
  state.batchPromise = getJSON("/api/slides/batch", { queries, flags }).then((data) => {
    state.batch = data;
    state.batchPromise = null;
    status(batchSlide, `${data.rows.length} queries, ${data.providers.length} providers.`);
    warnings(batchSlide, data.warnings);
    renderBatch(batchSlide, data);
    renderConclusions();
    return data;
  }).catch((err) => {
    state.batchPromise = null;
    status(batchSlide, String(err.message || err), "error");
    renderConclusions(err);
    return null;
  });
  renderConclusions();
  return state.batchPromise;
}

function precisionMix(precisions) {
  const total = Object.values(precisions).reduce((a, b) => a + b, 0);
  if (!total) return "–";
  return `<div class="mix" title="${esc(PRECISIONS.map((p) => `${p}: ${precisions[p] || 0}`).join(", "))}">${PRECISIONS.map((p, i) =>
    precisions[p] ? `<span style="width:${(100 * precisions[p]) / total}%;background:${PRECISION_SHADES[i]}"></span>` : "").join("")}</div>`;
}

function renderBatch(slide, data) {
  const p = data.providers;
  slide.querySelector(".providers").innerHTML = `<table><thead><tr><th>provider</th><th class="num">answered</th><th class="num">compared</th><th class="num">median to medoid</th><th class="num">p90</th><th class="num">odd one out</th><th>precision of first choices</th></tr></thead><tbody>${p.map((r) =>
    `<tr><td>${dot(r.provider)}${esc(r.provider)}</td><td class="num">${r.answered}/${r.asked}</td><td class="num">${r.compared}</td><td class="num">${metres(r.median_distance)}</td><td class="num">${metres(r.p90_distance)}</td><td class="num">${r.odd_one_out}</td><td>${precisionMix(r.precisions)}</td></tr>`).join("")}</tbody></table>
    <div class="legend" style="margin:.4em .7em">${PRECISIONS.map((name, i) => `<span><span class="sym" style="background:${PRECISION_SHADES[i]};height:.7em"></span>${name}</span>`).join("")}</div>`;
  const names = data.pairs.names;
  const all = data.pairs.median.flat().filter((v) => v);
  const hi = Math.log10(Math.max(10, ...all));
  const shade = (v) => {
    if (v === null) return "transparent";
    const t = Math.min(1, Math.log10(Math.max(v, 1)) / Math.max(hi, 1));
    return `rgba(13,107,107,${(0.06 + 0.5 * t).toFixed(2)})`;
  };
  slide.querySelector(".pairs").innerHTML = `<table class="matrix"><thead><tr><th>median distance between first choices</th>${names.map((n) => `<th class="num">${dot(n)}${esc(n)}</th>`).join("")}</tr></thead><tbody>${names.map((a, i) =>
    `<tr><td>${dot(a)}${esc(a)}</td>${names.map((b, j) => i === j ? '<td class="num muted">–</td>' : `<td class="num" style="background:${shade(data.pairs.median[i][j])}" title="${data.pairs.shared[i][j] ?? 0} queries">${metres(data.pairs.median[i][j])}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
  slide.querySelector(".rows").innerHTML = `<table><thead><tr><th>query</th><th class="num">providers</th><th class="num">agreement</th><th class="num">contradiction</th><th class="num">bounding radius</th><th>odd one out</th><th>flags</th></tr></thead><tbody>${data.rows.map((r) =>
    `<tr class="${r.flags.length ? "flagged" : ""}"><td>${esc(r.query)}</td><td class="num">${r.providers.length}/${r.asked ? r.asked.length : "?"}</td><td class="num">${share(r.agreement)}</td><td class="num">${share(r.contradiction)}</td><td class="num">${metres(r.mbc_radius)}</td><td>${r.odd_one_out ? dot(r.odd_one_out) + esc(r.odd_one_out) : ""}</td><td>${r.flags.map((f) => `<span class="badge warn">${esc(f)}</span>`).join("")}</td></tr>`).join("")}</tbody></table>`;
  const sample = data.rows.slice(0, 3).map((r) => `    ${py(r.query)},`);
  const top = data.providers[0];
  const second = data.providers[1];
  setCode(slide.querySelector(".code"), [
    "from errorgeopy import batch_report",
    "",
    "queries = [",
    ...sample,
    data.rows.length > 3 ? `    ...  # ${data.rows.length} in all` : "",
    "]",
    "results = list(pool.geocode_many(queries))",
    `report = batch_report(results, distance=${data.distance})`,
    top ? comment(`report.providers[${py(top.provider)}].median_distance`, metres(top.median_distance)) : "",
    top ? comment(`report.providers[${py(top.provider)}].odd_one_out`, String(top.odd_one_out)) : "",
    top && second ? comment(`report.median_distance(${py(top.provider)}, ${py(second.provider)})`, metres(data.pairs.median[0][1])) : "",
    "",
    "# the same from the shell, with the flagged queries:",
    `# errorgeopy geocode --input queries.txt --first --format report`,
    `# errorgeopy geocode --input queries.txt --first --format summary \\`,
    `#     ${data.flags.map((f) => `--flag '${f}'`).join(" ")}`,
  ].filter((l) => l !== "").join("\n"));
}

handlers.batch = (slide) => {
  const form = slide.querySelector("form.query");
  const queries = form.querySelector("textarea");
  const flags = form.querySelector("input[name=flags]");
  const fromUrl = state.params.get("batch");
  queries.value = fromUrl ? fromUrl.split("|").join("\n") : state.config.defaults.batch.join("\n");
  flags.value = state.config.defaults.flags.join(", ");
  form.addEventListener("submit", (e) => { e.preventDefault(); runBatch(queries.value, flags.value); });
  return {
    enter: () => {
      if (state.batch) renderBatch(slide, state.batch);
      else if (!state.batchPromise) runBatch(queries.value, flags.value);
    },
  };
};

// 12. Conclusions ---------------------------------------------------------------
function renderConclusions(error) {
  const slide = document.querySelector('[data-kind="conclusions"]');
  const list = slide.querySelector(".conclusions");
  const caveat = slide.querySelector(".caveat");
  if (error) { status(slide, `The batch failed: ${error.message || error}`, "error"); return; }
  if (state.batchPromise && !state.batch) { status(slide, "Running the batch from the previous slide…", "busy"); return; }
  if (state.batchPromise) status(slide, "Re-running the batch; these sentences are from the last run.", "busy");
  else status(slide, state.batch ? `From ${state.batch.rows.length} queries and ${state.batch.providers.length} providers, as run on the previous slide.` : "");
  if (!state.batch) return;
  list.innerHTML = state.batch.conclusions.map((s) => `<li>${esc(s)}</li>`).join("");
  caveat.textContent = state.batch.caveat;
}
handlers.conclusions = () => ({
  enter: () => {
    if (!state.batch && !state.batchPromise) {
      instance(document.querySelector('[data-kind="batch"]'));  // fills in the default queries
      const form = document.querySelector('[data-kind="batch"] form.query');
      runBatch(form.querySelector("textarea").value, form.querySelector("input[name=flags]").value);
    }
    renderConclusions();
  },
});

// 13. Getting started -----------------------------------------------------------
handlers.start = (slide) => {
  const flags = () => (state.batch ? state.batch.flags : state.config.defaults.flags);
  const draw = () => {
    setCode(slide.querySelector(".python"), [
      "from errorgeopy import GeocoderPool, Precision, batch_report",
      "",
      "pool = GeocoderPool()  # Nominatim, ArcGIS, Photon: free, no keys",
      'result = pool.geocode("High Street, Lower Hutt")',
      "",
      "result.medoid, result.mbc_radius, result.agreement(500)",
      "result.first_choices().odd_one_out()",
      "result.at_least(Precision.STREET).clusters()",
      "",
      'pool.reverse((-41.2296, 174.8829)).consensus',
      "batch_report(pool.geocode_many([\"Petone\", \"Springfield\"]))",
    ].join("\n"));
    setCode(slide.querySelector(".cli"), [
      'errorgeopy geocode "High Street, Lower Hutt"',
      "errorgeopy reverse -- -41.2296,174.8829",
      "",
      "# a file of addresses, cached, as a report",
      "errorgeopy geocode --input addresses.csv \\",
      "    --cache geocodes.sqlite --first --format report",
      "",
      "# only the queries that need a person",
      "errorgeopy geocode --input addresses.csv \\",
      "    --first --format summary \\",
      ...flags().map((f, i, all) => `    --flag '${f}'${i < all.length - 1 ? " \\" : ""}`),
    ].join("\n"));
  };
  return { enter: draw };
};

// ---------------------------------------------------------------- navigation

const instances = new Map();
const seen = new Set();
const dots = document.querySelector("nav .dots");
dots.innerHTML = slides.map((s, i) => `<button title="${i + 1}. ${esc(s.dataset.title)}" aria-label="Slide ${i + 1}: ${esc(s.dataset.title)}"></button>`).join("");
dots.querySelectorAll("button").forEach((b, i) => b.addEventListener("click", () => go(i)));

function go(i) {
  i = Math.max(0, Math.min(slides.length - 1, i));
  if (location.hash !== `#${i + 1}`) history.replaceState(null, "", `${location.pathname}${location.search}#${i + 1}`);
  show(i);
}

function show(i) {
  current = i;
  slides.forEach((s, j) => s.classList.toggle("active", j === i));
  seen.add(i);
  dots.querySelectorAll("button").forEach((b, j) => { b.classList.toggle("current", j === i); b.classList.toggle("seen", seen.has(j)); });
  document.querySelector("nav .count").textContent = `${i + 1} / ${slides.length}`;
  document.title = `${i + 1}. ${slides[i].dataset.title} · errorgeopy`;
  const slide = slides[i];
  const kind = slide.dataset.kind;
  if (!kind || !state.config || !handlers[kind]) return;
  const first = !instances.has(slide);
  const it = instance(slide);
  if (it.map) setTimeout(() => it.map.invalidateSize(), 0);
  if (first || kind === "conclusions" || kind === "start") it.enter();
}

// A slide's handler, made the first time it is needed.
function instance(slide) {
  if (!instances.has(slide)) instances.set(slide, handlers[slide.dataset.kind](slide));
  return instances.get(slide);
}

function fromHash() {
  const n = parseInt(location.hash.slice(1), 10);
  return Number.isFinite(n) ? n - 1 : 0;
}

document.querySelector("nav .prev").addEventListener("click", () => go(current - 1));
document.querySelector("nav .next").addEventListener("click", () => go(current + 1));
window.addEventListener("hashchange", () => show(Math.max(0, Math.min(slides.length - 1, fromHash()))));
document.addEventListener("keydown", (e) => {
  const t = e.target;
  if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable)) {
    if (e.key === "Escape") t.blur();
    return;
  }
  if (e.altKey || e.ctrlKey || e.metaKey) return;
  if (["ArrowRight", "PageDown", " "].includes(e.key)) { e.preventDefault(); go(current + 1); }
  else if (["ArrowLeft", "PageUp"].includes(e.key)) { e.preventDefault(); go(current - 1); }
  else if (e.key === "Home") go(0);
  else if (e.key === "End") go(slides.length - 1);
});

(async () => {
  try {
    state.config = await getJSON("/api/slides/config");
    state.config.providers.forEach((p) => colour(p.name));
    document.getElementById("title-providers").textContent = state.config.providers.map((p) => p.name).join(", ");
  } catch (err) {
    document.querySelectorAll(".status").forEach((el) => { el.textContent = `Could not reach the server: ${err.message || err}`; el.className = "status error"; });
  }
  show(Math.max(0, Math.min(slides.length - 1, fromHash())));
})();
