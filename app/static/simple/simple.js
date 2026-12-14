/* ReRouter simple UI: a plain form + map on the real road network (/api/v2). */
(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
  const LEVEL_COLOR = { Low: "#16a34a", Medium: "#f59e0b", High: "#dc2626" };
  const mins = (m) => `${Math.max(1, Math.round(m))} min`;

  const state = { from: null, to: null, hits: { from: [], to: [] }, info: null, plan: null, reports: [], version: -1 };
  const CLIENT = localStorage.getItem("rr.client") || `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
  try { localStorage.setItem("rr.client", CLIENT); } catch (_) { /* private mode */ }

  async function api(path, body) {
    const res = await fetch(`/api/v2/${path}`, body === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
    return data;
  }

  function message(text) {
    $("#msg").textContent = text || "";
    $("#msg").hidden = !text;
  }

  // map
  const map = L.map("map", { preferCanvas: true });
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, attribution: "&copy; OpenStreetMap contributors",
  }).addTo(map);
  const layer = L.layerGroup().addTo(map);
  const pins = { from: null, to: null };

  function setPin(which) {
    if (pins[which]) map.removeLayer(pins[which]);
    pins[which] = null;
    const p = state[which];
    if (!p) return;
    pins[which] = L.circleMarker([p.lat, p.lon], {
      radius: 8, weight: 3, color: "#fff", fillOpacity: 1, fillColor: which === "from" ? "#111827" : "#dc2626",
    }).bindTooltip(which === "from" ? "Start" : "Destination").addTo(map);
  }

  async function pointName(lat, lon) {
    const n = await api(`nearest?lat=${lat}&lon=${lon}`);
    return n.name === "Dropped pin" && n.area ? `Near ${n.area}` : n.name + (n.area ? `, ${n.area}` : "");
  }

  map.on("click", async (e) => {
    const which = !state.from ? "from" : !state.to ? "to" : "to";
    try {
      const name = await pointName(e.latlng.lat, e.latlng.lng);
      state[which] = { name, lat: e.latlng.lat, lon: e.latlng.lng };
      $(`#${which}`).value = name;
      setPin(which);
      message("");
    } catch (err) {
      message("That point is outside the mapped area.");
    }
  });

  // place inputs with suggestions
  function bindPlace(which) {
    const input = $(`#${which}`);
    let timer;
    input.addEventListener("input", () => {
      clearTimeout(timer);
      const exact = state.hits[which].find((h) => h.name === input.value);
      if (exact) { choose(which, exact); return; }
      state[which] = null;
      timer = setTimeout(async () => {
        if (input.value.trim().length < 2) return;
        const hits = await api(`search?q=${encodeURIComponent(input.value)}&limit=8`).catch(() => []);
        state.hits[which] = hits;
        $(`#${which}-list`).innerHTML = hits.map((h) =>
          `<option value="${esc(h.name)}">${esc([h.label, h.area].filter(Boolean).join(", "))}</option>`).join("");
        const match = hits.find((h) => h.name.toLowerCase() === input.value.trim().toLowerCase());
        if (match) choose(which, match);
      }, 200);
    });
  }
  // Online search (OpenStreetMap Nominatim, through our server). Runs only on Enter or on
  // "Find route", never per keystroke, as its usage policy asks.
  async function resolveOnline(which) {
    const input = $(`#${which}`);
    const q = input.value.trim();
    if (q.length < 2) return false;
    const offline = state.hits[which] && state.hits[which][0];
    if (offline && offline.cat !== "online") {      // best match from the downloaded map first
      input.value = offline.name;
      choose(which, offline);
      return true;
    }
    if (q.length < 3) return false;
    message(`Searching the online map for “${q}”…`);
    const r = await api(`geocode?q=${encodeURIComponent(q)}&limit=6`).catch(() => ({ available: false, results: [] }));
    if (!r.results || !r.results.length) {
      message(r.available
        ? `The online map found nothing called “${q}” in this region. Try another name, or click the map.`
        : "Online search isn't reachable right now. Pick a suggestion from the list, or click the map.");
      return false;
    }
    state.hits[which] = r.results;
    $(`#${which}-list`).innerHTML = r.results.map((h) =>
      `<option value="${esc(h.name)}">${esc([h.label, h.area].filter(Boolean).join(", "))}</option>`).join("");
    const h = r.results[0];
    input.value = h.name;
    choose(which, h);
    message(`Found ${h.name}${h.area ? `, ${h.area}` : ""} on the online map.`);
    return true;
  }
  for (const which of ["from", "to"]) {
    $(`#${which}`).addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && !state[which]) { ev.preventDefault(); resolveOnline(which); }
    });
  }

  function choose(which, hit) {
    state[which] = { name: hit.name, lat: hit.lat, lon: hit.lon };
    setPin(which);
  }
  bindPlace("from");
  bindPlace("to");

  function nowInZone() {
    const parts = new Intl.DateTimeFormat("en-GB", {
      timeZone: state.info?.region.timezone || "Asia/Kolkata", weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).formatToParts(new Date());
    const get = (t) => parts.find((p) => p.type === t).value;
    return { day: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].indexOf(get("weekday")), time: `${get("hour")}:${get("minute")}` };
  }
  function useNow() {
    const n = nowInZone();
    $("#day").value = Math.max(0, n.day);
    $("#time").value = n.time;
  }
  $("#day").innerHTML = DAYS.map((d, i) => `<option value="${i}">${d}</option>`).join("");
  useNow();
  $("#now").addEventListener("click", useNow);
  $("#reset").addEventListener("click", () => {
    state.from = state.to = null;
    $("#from").value = $("#to").value = "";
    setPin("from"); setPin("to");
    layer.clearLayers();
    $("#results").hidden = true;
    message("");
  });

  function clock(h, m) {
    return `${h % 12 === 0 ? 12 : h % 12}:${String(m).padStart(2, "0")} ${h >= 12 ? "PM" : "AM"}`;
  }

  function bar(route) {
    return ["Low", "Medium", "High"].map((l) =>
      `<i style="width:${route.traffic_share[l] * 100}%;background:${LEVEL_COLOR[l]}"></i>`).join("");
  }

  async function findRoute() {
    for (const which of ["from", "to"]) {
      if (!state[which] && $(`#${which}`).value.trim().length >= 2 && !(await resolveOnline(which))) return;
    }
    if (!state.from || !state.to) {
      message("Pick a start and a destination from the suggestions, or click the map.");
      return;
    }
    message("");
    const [hour, minute] = $("#time").value.split(":").map(Number);
    const body = {
      origin: { lat: state.from.lat, lon: state.from.lon }, destination: { lat: state.to.lat, lon: state.to.lon },
      day: +$("#day").value, hour, minute, weather: $("#weather").value, vehicle: $("#vehicle").value, seed: 1,
    };
    state.body = body;
    $("#ext").textContent = "";
    extLayer.clearLayers();
    $("#go").disabled = true;
    $("#go").textContent = "Finding…";
    try {
      const plan = await api("plan", body);
      if (plan.error) { message(plan.error); return; }
      state.plan = plan;
      draw(plan, hour, minute);
      remember();
      api("departure", { ...body, before: 1, after: 3 }).then((d) => {
        const best = d.best;
        $("#leave").textContent = best && best.hour !== hour && d.desired.minutes - best.minutes >= 1
          ? `Tip: leaving at ${clock(best.hour, 0)} usually takes about ${mins(best.minutes)} instead of ${mins(d.desired.minutes)}.`
          : "This is a good time to leave compared with the next few hours.";
      }).catch(() => { $("#leave").textContent = ""; });
    } catch (err) {
      message(err.message);
    } finally {
      $("#go").disabled = false;
      $("#go").textContent = "Find route";
    }
  }
  $("#go").addEventListener("click", findRoute);

  // Ask the OSRM routing service for the same trip and time its route on our traffic model.
  const extLayer = L.layerGroup().addTo(map);
  $("#ext-go").addEventListener("click", async () => {
    if (!state.body) return;
    $("#ext").textContent = "Asking OSRM…";
    extLayer.clearLayers();
    try {
      const c = await api("external", { ...state.body, provider: "osrm", now: false });
      if (!c.available) { $("#ext").textContent = c.reason || "OSRM is not available right now."; return; }
      L.polyline(c.theirs.coords, { color: "#c2410c", weight: 4, dashArray: "8 8" }).addTo(extLayer);
      $("#ext").textContent = c.summary.join(" ");
    } catch (err) {
      $("#ext").textContent = err.message;
    }
  });

  function draw(plan, hour, minute) {
    layer.clearLayers();
    const fastest = plan.routes[0];
    const shortest = plan.routes.find((r) => r.id === "shortest");
    if (shortest) L.polyline(shortest.segments.map((s) => s.coords), { color: "#9ca3af", weight: 6, opacity: 0.9 }).addTo(layer);
    const line = L.polyline(fastest.segments.map((s) => s.coords), { color: "#2563eb", weight: 6 }).addTo(layer);
    map.fitBounds(line.getBounds().extend(shortest ? L.polyline(shortest.segments.map((s) => s.coords)).getBounds() : line.getBounds()), { padding: [30, 30] });

    const c = plan.comparison;
    $("#summary").textContent = c.same_as_shortest
      ? `${mins(fastest.minutes)} · the shortest route is also the fastest`
      : c.saved_min >= 0.5
        ? `${mins(fastest.minutes)} by the fastest route, ${mins(c.saved_min)} quicker than the shortest`
        : `${mins(fastest.minutes)} by the fastest route, about the same as the shortest`;
    const arrive = (m) => { const t = Math.round(hour * 60 + minute + m) % 1440; return clock(Math.floor(t / 60), t % 60); };
    $("#compare").innerHTML = plan.routes.filter((r) => r.id !== "alternative").map((r) => `
      <div class="opt${r.id === "fastest" ? " best" : ""}">
        <div class="lbl">${r.id === "fastest" ? "Fastest (recommended)" : "Shortest distance"}</div>
        <b>${mins(r.minutes)}</b> · ${r.km.toFixed(1)} km
        <p>Arrive ${arrive(r.minutes)}${r.via ? ` · via ${esc(r.via)}` : ""}</p>
        <p>${esc(r.context || "")}</p>
        <div class="bar">${bar(r)}</div>
      </div>`).join("");
    $("#steps").innerHTML = fastest.steps.map((s) =>
      `<li>${esc(s.text)}${s.m ? `<span>${s.m < 1000 ? `${Math.round(s.m / 10) * 10} m` : `${(s.m / 1000).toFixed(1)} km`}</span>` : ""}</li>`).join("");
    fillReportRoads(plan);
    $("#results").hidden = false;
  }

  // recent trips, kept on this device
  function recentTrips() { try { return JSON.parse(localStorage.getItem("rr.recent")) || []; } catch (_) { return []; } }
  function remember() {
    const t = { from: state.from, to: state.to };
    const same = (a, b) => Math.abs(a.lat - b.lat) < 2e-4 && Math.abs(a.lon - b.lon) < 2e-4;
    const list = [t, ...recentTrips().filter((x) => !(same(x.from, t.from) && same(x.to, t.to)))].slice(0, 5);
    try { localStorage.setItem("rr.recent", JSON.stringify(list)); } catch (_) { /* private mode */ }
    showRecent();
  }
  function showRecent() {
    const list = recentTrips();
    $("#recent").hidden = !list.length;
    $("#recent-list").innerHTML = list.map((t, i) => `<li><button type="button" data-i="${i}">${esc(t.from.name)} → ${esc(t.to.name)}</button></li>`).join("");
    document.querySelectorAll("#recent-list button").forEach((b) => b.addEventListener("click", () => {
      const t = recentTrips()[+b.dataset.i];
      state.from = t.from; state.to = t.to;
      $("#from").value = t.from.name; $("#to").value = t.to.name;
      setPin("from"); setPin("to");
      findRoute();
    }));
  }
  showRecent();

  // road reports shared by every user
  const reportLayer = L.layerGroup().addTo(map);
  async function loadReports() {
    let d;
    try { d = await api("reports"); } catch (_) { return; }
    const changed = d.version !== state.version;
    state.version = d.version;
    state.reports = d.reports;
    reportLayer.clearLayers();
    for (const r of d.reports) {
      if (r.lat == null) continue;
      L.circleMarker([r.lat, r.lon], { radius: 7, weight: 2, color: "#fff", fillOpacity: 1, fillColor: r.kind === "closed" ? "#374151" : "#991b1b" })
        .bindTooltip(`${esc(r.road || "Road")}: ${r.kind === "closed" ? "closed" : "heavy traffic"} (reported ${Math.round(r.age_min)} min ago${r.confirms ? `, confirmed ${r.confirms}×` : ""})`)
        .addTo(reportLayer);
    }
    $("#reports-note").textContent = d.reports.length ? `${d.reports.length} live report${d.reports.length === 1 ? "" : "s"} from drivers. Routes avoid them.` : "";
    return changed;
  }
  setInterval(() => { if (!document.hidden) loadReports(); }, 20000);
  loadReports();

  function fillReportRoads(plan) {
    const seen = new Map();
    for (const s of plan.routes[0].segments) if (s.name && !seen.has(s.name)) seen.set(s.name, s.seg);
    $("#report-road").innerHTML = [...seen].map(([name, seg]) => `<option value="${seg}">${esc(name)}</option>`).join("")
      || '<option value="">No named roads on this route</option>';
    $("#report-msg").textContent = "";
  }
  async function report(kind) {
    const seg = +$("#report-road").value;
    if (!$("#report-road").value) return;
    try {
      const r = await api("reports", { seg, kind, client: CLIENT });
      await loadReports();
      await findRoute();
      $("#report-msg").textContent = r.merged ? "Thanks, that confirms an existing report." : "Thanks. Reported to everyone, and the route above now avoids it.";
    } catch (err) { $("#report-msg").textContent = err.message; }
  }
  $("#report-jam").addEventListener("click", () => report("jam"));
  $("#report-closed").addEventListener("click", () => report("closed"));

  if ("serviceWorker" in navigator && (location.protocol === "https:" || ["localhost", "127.0.0.1"].includes(location.hostname))) {
    navigator.serviceWorker.register("/sw.js").catch(() => { /* works without it */ });
  }

  // start
  api("info").then((info) => {
    state.info = info;
    $("#region").textContent = `${info.region.name} · real roads from OpenStreetMap`;
    $("#attr").textContent = info.attribution;
    map.setView(info.region.center, info.region.zoom || 12);
    useNow();
    api("weather").then((w) => {
      if (!w.available) { $("#weather-note").textContent = "Live weather isn't available, so pick it by hand."; return; }
      $("#weather").value = w.condition;
      const t = w.temperature_c != null ? `, ${Math.round(w.temperature_c)}°C` : "";
      $("#weather-note").textContent = `Live weather now: ${w.description}${t} (Open-Meteo). Traffic comes from the model for the day and time above.`;
    }).catch(() => {});
  }).catch((err) => {
    map.setView([30.7, 76.75], 11);
    $("#region").textContent = "Road network not loaded";
    message(`${err.message} Run: python scripts/fetch_network.py`);
  });
})();
