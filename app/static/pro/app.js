/* ReRouter pro UI: map-first trip planner on the real road network (talks to /api/v2). */
(() => {
  "use strict";

  // ------------------------------------------------------------------ helpers
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const icon = (id, cls = "ic") => `<svg class="${cls}"><use href="#${id}"/></svg>`;
  const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
  const COLORS = { Low: "#22a565", Medium: "#f0a028", High: "#e0453a", jam: "#8e1d1d", closed: "#5b6472" };
  const LEVELS = ["Low", "Medium", "High"];
  const ROAD_WEIGHT = { motorway: 4.5, trunk: 4.5, primary: 3.6, secondary: 2.8, tertiary: 2.2 };

  function debounce(fn, ms) {
    let t;
    return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
  }

  function fmtClock(h, m = 0) {
    const ap = h >= 12 ? "PM" : "AM";
    const hh = h % 12 === 0 ? 12 : h % 12;
    return `${hh}:${String(m).padStart(2, "0")} ${ap}`;
  }
  const fmtHour = (h) => fmtClock(h, 0).replace(":00", "");
  function fmtMin(min) {
    const m = Math.max(1, Math.round(min));
    if (m < 60) return `${m} min`;
    return `${Math.floor(m / 60)} h ${m % 60 ? (m % 60) + " min" : ""}`.trim();
  }
  const fmtKm = (km) => (km < 1 ? `${Math.round(km * 1000)} m` : `${km.toFixed(km < 10 ? 1 : 0)} km`);
  const fmtM = (m) => (m < 1000 ? `${Math.round(m / 10) * 10} m` : `${(m / 1000).toFixed(1)} km`);
  const pct = (x) => `${Math.round(x * 100)}%`;

  async function api(path, body) {
    const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
    const res = await fetch(`/api/v2/${path}`, opt);
    let data = {};
    try { data = await res.json(); } catch (_) { /* empty */ }
    if (!res.ok) {
      const err = new Error(data.error || `Request failed (${res.status})`);
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  function decode(flat) {
    const out = [];
    let la = 0, lo = 0;
    for (let i = 0; i < flat.length; i += 2) {
      la += flat[i]; lo += flat[i + 1];
      out.push([la / 1e5, lo / 1e5]);
    }
    return out;
  }

  let toastTimer;
  function toast(msg) {
    const t = $("#toast");
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (t.hidden = true), 2600);
  }

  // ------------------------------------------------------------------ state
  const S = {
    info: null,
    tz: "Asia/Kolkata",
    from: null, // {name, lat, lon}
    to: null,
    time: { mode: "now", day: 2, hour: 9, minute: 0 },
    vehicle: "Car",
    weather: "Clear",
    weatherSource: "manual", // or "live"
    live: null,
    seed: 1,
    incidents: {}, // seg -> "jam" | "closed"
    plan: null,
    selected: "fastest",
    tab: "steps",
    trafficOn: true,
    planSeq: 0,
  };

  function nowInTz() {
    const parts = new Intl.DateTimeFormat("en-GB", { timeZone: S.tz, weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })
      .formatToParts(new Date());
    const get = (t) => parts.find((p) => p.type === t)?.value;
    const day = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].indexOf(get("weekday"));
    return { day: Math.max(0, day), hour: +get("hour") % 24, minute: +get("minute") };
  }

  function when() {
    if (S.time.mode === "now") return nowInTz();
    return { day: S.time.day, hour: S.time.hour, minute: S.time.minute };
  }

  function conditions() {
    const w = when();
    return { hour: w.hour, minute: w.minute, day: w.day, weather: S.weather, vehicle: S.vehicle, seed: S.seed, incidents: S.incidents };
  }

  function tripBody(extra = {}) {
    return { ...conditions(), origin: { lat: S.from.lat, lon: S.from.lon }, destination: { lat: S.to.lat, lon: S.to.lon }, ...extra };
  }

  // ------------------------------------------------------------------ map
  const map = L.map("map", { zoomControl: false, preferCanvas: true, attributionControl: true, minZoom: 9 });
  L.control.zoom({ position: "bottomright" }).addTo(map);
  map.attributionControl.setPrefix(false);
  const canvas = L.canvas({ padding: 0.4, tolerance: 6 });
  [["basemap", 300], ["traffic", 410], ["routeAlt", 420], ["routeCasing", 425], ["route", 430], ["search", 440], ["incidents", 610]].forEach(([n, z]) => {
    map.createPane(n).style.zIndex = z;
  });
  const trafficRenderer = L.canvas({ pane: "traffic", padding: 0.4, tolerance: 6 });
  const routeRenderer = L.canvas({ pane: "route", padding: 0.5, tolerance: 8 });
  const altRenderer = L.canvas({ pane: "routeAlt", padding: 0.5, tolerance: 8 });
  const searchRenderer = L.canvas({ pane: "search", padding: 0.3 });

  let tileErrors = 0, tilesFailed = false;
  const tiles = L.tileLayer("https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png", {
    subdomains: "abcd", maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors &copy; <a href="https://carto.com/attributions">CARTO</a>',
  }).addTo(map);
  tiles.on("tileerror", () => {
    tileErrors += 1;
    if (tileErrors >= 6 && !tilesFailed) {
      tilesFailed = true;
      map.removeLayer(tiles);
      drawOfflineBasemap();
    }
  });

  async function drawOfflineBasemap() {
    try {
      const b = await api("network/basemap");
      const renderer = L.canvas({ pane: "basemap", padding: 0.3 });
      const minor = [], major = [];
      const majorSet = new Set(["motorway", "trunk", "primary", "secondary", "motorway_link", "trunk_link", "primary_link"]);
      b.geom.forEach((g, i) => (majorSet.has(b.classes[b.cls[i]]) ? major : minor).push(decode(g)));
      L.polyline(minor, { renderer, color: "#d5d9e0", weight: 1.2, interactive: false }).addTo(map);
      L.polyline(major, { renderer, color: "#bcc3cd", weight: 2.6, interactive: false }).addTo(map);
      map.attributionControl.addAttribution("Offline map drawn from OpenStreetMap roads");
      toast("Map tiles are offline, so the roads are drawn from the downloaded network");
    } catch (_) { /* keep going without a basemap */ }
  }

  // markers
  const pinA = L.divIcon({ className: "", html: '<div class="pin-a"></div>', iconSize: [18, 18], iconAnchor: [9, 9] });
  const pinB = L.divIcon({
    className: "pin-b", iconSize: [30, 30], iconAnchor: [15, 29],
    html: '<svg viewBox="0 0 24 24"><path d="M12 22s-7-6.7-7-12a7 7 0 0 1 14 0c0 5.3-7 12-7 12z" fill="#e0453a" stroke="#fff" stroke-width="1.6"/><circle cx="12" cy="10" r="2.6" fill="#fff"/></svg>',
  });
  const markers = { from: null, to: null };

  function placeMarker(which) {
    const p = S[which];
    if (markers[which]) { map.removeLayer(markers[which]); markers[which] = null; }
    if (!p) return;
    const m = L.marker([p.lat, p.lon], { icon: which === "from" ? pinA : pinB, draggable: true, keyboard: false, zIndexOffset: 1000 });
    m.on("dragend", async () => {
      const ll = m.getLatLng();
      await setFromPoint(which, ll.lat, ll.lng);
    });
    m.addTo(map);
    markers[which] = m;
  }

  // ------------------------------------------------------------------ traffic layer
  const traffic = { ids: [], cls: [], coords: [], layer: L.layerGroup(), byId: new Map(), levels: "", closed: new Set(), share: null };

  async function loadMainRoads() {
    const m = await api("network/main");
    traffic.ids = m.ids;
    traffic.cls = m.cls;
    traffic.coords = m.geom.map(decode);
    traffic.ids.forEach((id, i) => traffic.byId.set(id, i));
  }

  async function refreshTraffic() {
    if (!traffic.ids.length) return;
    let t;
    try { t = await api("network/traffic", conditions()); } catch (_) { return; }
    traffic.levels = t.levels;
    traffic.closed = new Set(t.closed);
    traffic.share = t.network_share;
    drawTraffic();
    updateScenario();
  }

  function segColor(seg, level) {
    const inc = S.incidents[seg];
    if (inc === "closed") return COLORS.closed;
    if (inc === "jam") return COLORS.jam;
    return COLORS[level];
  }

  function drawTraffic() {
    traffic.layer.clearLayers();
    if (!S.trafficOn || !traffic.levels) return;
    // one polyline per colour and weight keeps the canvas fast with thousands of roads
    const groups = new Map();
    traffic.ids.forEach((id, i) => {
      const lvl = LEVELS[+traffic.levels[i]];
      const color = traffic.closed.has(id) ? COLORS.closed : segColor(id, lvl);
      const w = ROAD_WEIGHT[traffic.cls[i]] || 2.2;
      const key = `${color}|${w}`;
      if (!groups.has(key)) groups.set(key, { color, w, lines: [], ids: [] });
      const g = groups.get(key);
      g.lines.push(traffic.coords[i]);
      g.ids.push(id);
    });
    for (const g of groups.values()) {
      const pl = L.polyline(g.lines, { renderer: trafficRenderer, color: g.color, weight: g.w, opacity: 0.72, lineCap: "round" });
      pl.on("click", (ev) => {
        L.DomEvent.stopPropagation(ev);
        const seg = nearestSegIn(g, ev.latlng);
        if (seg != null) openRoad(seg, ev.latlng);
      });
      traffic.layer.addLayer(pl);
    }
    if (!map.hasLayer(traffic.layer)) traffic.layer.addTo(map);
  }

  function nearestSegIn(group, ll) {
    const p = map.latLngToLayerPoint(ll);
    let best = null, bestD = Infinity;
    group.lines.forEach((line, k) => {
      for (let i = 1; i < line.length; i++) {
        const a = map.latLngToLayerPoint(line[i - 1]), b = map.latLngToLayerPoint(line[i]);
        const d = L.LineUtil.pointToSegmentDistance(p, a, b);
        if (d < bestD) { bestD = d; best = group.ids[k]; }
      }
    });
    return bestD < 14 ? best : null;
  }

  // ------------------------------------------------------------------ road popover + incidents
  const incidentLayer = L.layerGroup().addTo(map);
  const segMid = new Map(); // seg -> [lat, lon]

  async function openRoad(seg, latlng) {
    let s;
    try { s = await api(`segment/${seg}`, conditions()); } catch (e) { toast(e.message); return; }
    const mid = s.coords[Math.floor(s.coords.length / 2)];
    segMid.set(seg, mid);
    const inc = S.incidents[seg];
    const levelText = !s.open ? "Closed" : inc === "jam" ? "Jam reported" : { Low: "Free flow", Medium: "Busy", High: "Heavy traffic" }[s.level];
    const html = `<div class="road-pop">
      <h4>${esc(s.name)}</h4>
      <div class="sub">${esc(s.cls.replace(/_/g, " "))} road · ${fmtM(s.m)}${s.oneway ? " · one way" : ""}</div>
      <div class="kv">
        <span>Now</span><span><b style="color:${segColor(seg, s.level)}">${levelText}</b>${s.open ? `, about ${Math.round(s.kmh)} km/h` : ""}</span>
        <span>Free flow</span><span>${Math.round(s.free_flow)} km/h${s.speed_limit ? ` (limit ${s.speed_limit})` : ""}</span>
        <span>ML factor</span><span>× ${s.factor.toFixed(2)} for ${esc(s.level)} traffic in ${esc(S.weather)}</span>
      </div>
      <div class="acts">
        ${inc ? `<button class="btn small" data-inc="clear">${icon("i-check", "ic sm")}Clear report</button>` : `
        <button class="btn small" data-inc="jam">${icon("i-alert", "ic sm")}Report jam</button>
        <button class="btn small" data-inc="closed">${icon("i-block", "ic sm")}Close road</button>`}
      </div></div>`;
    const pop = L.popup({ maxWidth: 300, autoPanPaddingTopLeft: [430, 20] }).setLatLng(latlng || mid).setContent(html).openOn(map);
    const el = pop.getElement();
    $$("[data-inc]", el).forEach((b) => b.addEventListener("click", () => {
      const kind = b.dataset.inc;
      if (kind === "clear") delete S.incidents[seg]; else S.incidents[seg] = kind;
      map.closePopup();
      onIncidentsChanged(kind === "clear" ? "Report cleared" : kind === "jam" ? "Jam reported. Routes updated." : "Road closed. Routes updated.");
    }));
  }

  function drawIncidents() {
    incidentLayer.clearLayers();
    for (const [seg, kind] of Object.entries(S.incidents)) {
      const mid = segMid.get(+seg);
      if (!mid) continue;
      const ic = L.divIcon({ className: "", iconSize: [24, 24], iconAnchor: [12, 12],
        html: `<div class="inc-icon ${kind}">${icon(kind === "jam" ? "i-alert" : "i-block")}</div>` });
      L.marker(mid, { icon: ic, pane: "incidents", keyboard: false })
        .on("click", () => openRoad(+seg, L.latLng(mid))).addTo(incidentLayer);
    }
    const n = Object.keys(S.incidents).length;
    const btn = $("#clear-incidents");
    btn.hidden = n === 0;
    btn.textContent = n === 1 ? "Clear 1 report" : `Clear ${n} reports`;
  }

  async function ensureIncidentMids() {
    const missing = Object.keys(S.incidents).map(Number).filter((s) => !segMid.has(s));
    await Promise.all(missing.map(async (seg) => {
      try {
        const s = await api(`segment/${seg}`, conditions());
        segMid.set(seg, s.coords[Math.floor(s.coords.length / 2)]);
      } catch (_) { delete S.incidents[seg]; }
    }));
  }

  function onIncidentsChanged(msg) {
    drawIncidents();
    refreshTraffic();
    if (S.from && S.to) planTrip();
    saveUrl();
    if (msg) toast(msg);
  }

  // ------------------------------------------------------------------ scenario bar
  function updateScenario() {
    const w = when();
    const peak = (S.info?.peak_hours || []).includes(w.hour);
    let text = `${S.time.mode === "now" ? "Now" : DAYS[w.day].slice(0, 3)}, ${fmtClock(w.hour, w.minute)}${peak ? " (peak hour)" : ""} · ${S.weather}`;
    if (traffic.share) text += ` · heavy on ${pct(traffic.share.High)} of roads`;
    if (S.seed !== 1) text += ` · day ${S.seed}`;
    $("#scenario-text").textContent = text;
  }

  // ------------------------------------------------------------------ search box
  const inputs = { from: $("#from"), to: $("#to") };
  const sug = $("#suggest");
  let sugFor = null, sugItems = [], sugIndex = -1;

  function setInput(which) {
    const p = S[which];
    inputs[which].value = p ? p.name : "";
    $(`[data-clear="${which}"]`).hidden = !p;
  }

  function highlight(name, q) {
    const i = name.toLowerCase().indexOf(q.toLowerCase());
    if (!q || i < 0) return esc(name);
    return esc(name.slice(0, i)) + "<mark>" + esc(name.slice(i, i + q.length)) + "</mark>" + esc(name.slice(i + q.length));
  }

  function catIcon(cat) {
    if (cat === "road") return "i-t-straight";
    if (cat.startsWith("place:")) return "i-pin";
    return "i-pin";
  }

  function renderSuggest(items, q) {
    sugItems = items;
    sugIndex = items.length ? 0 : -1;
    if (!items.length) {
      sug.innerHTML = q ? `<div class="sg-empty">No match for “${esc(q)}”. Try a sector, market or road name, or click the map.</div>` : "";
      sug.hidden = !q;
      return;
    }
    sug.innerHTML = items.map((it, i) => `
      <div class="sg-item${it.action ? " action" : ""}${i === sugIndex ? " active" : ""}" role="option" data-i="${i}">
        <span class="sg-icon">${icon(it.action ? "i-locate" : catIcon(it.cat || ""), "ic sm")}</span>
        <span><div class="sg-name">${it.action ? esc(it.name) : highlight(it.name, q)}</div>
        <div class="sg-meta">${esc([it.label, it.area].filter(Boolean).join(" · "))}</div></span>
      </div>`).join("");
    sug.hidden = false;
    $$(".sg-item", sug).forEach((el) => el.addEventListener("mousedown", (ev) => { ev.preventDefault(); choose(+el.dataset.i); }));
  }

  function defaultSuggestions() {
    const items = [{ action: "locate", name: "Your location", label: "Uses this device's location" },
      { action: "map", name: "Choose on the map", label: "Click any road" }];
    for (const l of S.info?.landmarks || []) items.push({ ...l, name: l.name });
    return items;
  }

  const runSearch = debounce(async (which, q) => {
    if (sugFor !== which) return;
    if (q.trim().length < 2) { renderSuggest(defaultSuggestions(), ""); return; }
    try {
      const hits = await api(`search?q=${encodeURIComponent(q)}&limit=8`);
      if (sugFor === which && inputs[which].value === q) renderSuggest(hits, q);
    } catch (_) { /* ignore */ }
  }, 140);

  function closeSuggest() { sug.hidden = true; sugFor = null; }

  let pickingFor = null;
  async function choose(i) {
    const it = sugItems[i];
    const which = sugFor;
    if (!it || !which) return;
    closeSuggest();
    inputs[which].blur();
    if (it.action === "locate") return locate(which);
    if (it.action === "map") {
      pickingFor = which;
      inputs[which].classList.add("picking");
      inputs[which].value = "";
      inputs[which].placeholder = "Click a road on the map…";
      return;
    }
    S[which] = { name: it.name, lat: it.lat, lon: it.lon };
    afterPlaceSet(which, true);
  }

  for (const which of ["from", "to"]) {
    const el = inputs[which];
    el.addEventListener("focus", () => {
      sugFor = which;
      el.select();
      runSearch(which, el.value === (S[which]?.name || "") ? "" : el.value);
    });
    el.addEventListener("input", () => { sugFor = which; runSearch(which, el.value); });
    el.addEventListener("blur", () => setTimeout(() => {
      if (document.activeElement !== el) { if (sugFor === which) closeSuggest(); setInput(which); }
    }, 120));
    el.addEventListener("keydown", (ev) => {
      if (sug.hidden) return;
      if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
        ev.preventDefault();
        if (!sugItems.length) return;
        sugIndex = (sugIndex + (ev.key === "ArrowDown" ? 1 : -1) + sugItems.length) % sugItems.length;
        $$(".sg-item", sug).forEach((n, i) => n.classList.toggle("active", i === sugIndex));
      } else if (ev.key === "Enter") {
        ev.preventDefault();
        if (sugIndex >= 0) choose(sugIndex);
      } else if (ev.key === "Escape") {
        closeSuggest(); el.blur();
      }
    });
  }

  $$("[data-clear]").forEach((b) => b.addEventListener("click", () => {
    const which = b.dataset.clear;
    S[which] = null;
    setInput(which);
    placeMarker(which);
    clearPlan();
    saveUrl();
    inputs[which].focus();
  }));

  $("#swap").addEventListener("click", () => {
    [S.from, S.to] = [S.to, S.from];
    setInput("from"); setInput("to");
    placeMarker("from"); placeMarker("to");
    if (S.from && S.to) planTrip(); else saveUrl();
  });

  function renderQuick() {
    const q = $("#quick");
    q.innerHTML = (S.info?.landmarks || []).map((l, i) => `<button data-i="${i}" title="${esc(l.name)}">${esc(l.short)}</button>`).join("");
    $$("button", q).forEach((b) => b.addEventListener("click", () => {
      const l = S.info.landmarks[+b.dataset.i];
      const which = !S.from ? "from" : !S.to ? "to" : "to";
      S[which] = { name: l.name, lat: l.lat, lon: l.lon };
      afterPlaceSet(which, true);
    }));
  }

  function afterPlaceSet(which, fly) {
    setInput(which);
    placeMarker(which);
    inputs[which].classList.remove("picking");
    if (S.from && S.to) planTrip();
    else {
      if (fly) map.flyTo([S[which].lat, S[which].lon], Math.max(map.getZoom(), 14), { duration: 0.6 });
      if (which === "from" && !S.to) setTimeout(() => inputs.to.focus(), 50);
      saveUrl();
    }
  }

  async function setFromPoint(which, lat, lon) {
    try {
      const n = await api(`nearest?lat=${lat}&lon=${lon}`);
      const name = n.name === "Dropped pin" && n.area ? `Near ${n.area}` : n.name + (n.area ? `, ${n.area}` : "");
      S[which] = { name, lat, lon };
    } catch (e) {
      toast(e.status === 400 ? "That point is outside the mapped area" : e.message);
      placeMarker(which);
      return;
    }
    afterPlaceSet(which, false);
  }

  function locate(which = "from") {
    if (!navigator.geolocation) { toast("This browser cannot share its location"); return; }
    toast("Finding your location…");
    navigator.geolocation.getCurrentPosition((pos) => {
      const { latitude: lat, longitude: lon } = pos.coords;
      const [s, w, n, e] = S.info.bbox;
      if (lat < s || lat > n || lon < w || lon > e) { toast(`You're outside the mapped area (${S.info.region.name})`); return; }
      setFromPoint(which, lat, lon).then(() => {
        if (S[which]) { S[which].name = "Your location"; setInput(which); saveUrl(); }
      });
    }, () => toast("Location was not shared"), { enableHighAccuracy: true, timeout: 8000 });
  }

  // map clicks: pick mode, else fill the empty end, else ask
  map.on("click", (ev) => {
    const { lat, lng } = ev.latlng;
    if (pickingFor) {
      const which = pickingFor;
      pickingFor = null;
      inputs[which].placeholder = which === "from" ? "Start: a place, area or road" : "Destination";
      setFromPoint(which, lat, lng);
      return;
    }
    if (!S.from) return setFromPoint("from", lat, lng);
    if (!S.to) return setFromPoint("to", lat, lng);
    const pop = L.popup({ closeButton: false, offset: [0, -4] }).setLatLng(ev.latlng).setContent(
      `<div class="map-menu"><button data-w="from">${icon("i-t-depart", "ic sm")} Start from here</button><button data-w="to">${icon("i-pin", "ic sm")} Go here</button></div>`).openOn(map);
    $$("[data-w]", pop.getElement()).forEach((b) => b.addEventListener("click", () => { map.closePopup(); setFromPoint(b.dataset.w, lat, lng); }));
  });

  // ------------------------------------------------------------------ options: time, vehicle, weather
  const timePop = $("#time-pop"), weatherPop = $("#weather-pop");

  function togglePop(pop, btn, open) {
    const show = open ?? pop.hidden;
    [timePop, weatherPop].forEach((p) => { if (p !== pop) p.hidden = true; });
    pop.hidden = !show;
    btn.setAttribute("aria-expanded", String(show));
  }

  $("#t-day").innerHTML = DAYS.map((d, i) => `<option value="${i}">${d}</option>`).join("");
  function syncTimeUI() {
    $$("#time-mode button").forEach((b) => b.classList.toggle("on", b.dataset.m === S.time.mode));
    $("#time-fields").classList.toggle("disabled", S.time.mode === "now");
    $("#t-day").value = S.time.day;
    $("#t-time").value = `${String(S.time.hour).padStart(2, "0")}:${String(S.time.minute).padStart(2, "0")}`;
    const w = when();
    $("#time-label").textContent = S.time.mode === "now" ? "Leave now" : `${DAYS[w.day].slice(0, 3)} ${fmtClock(w.hour, w.minute)}`;
    const peak = (S.info?.peak_hours || []).includes(w.hour);
    $("#t-note").textContent = peak ? "Peak hour: roads are busier in the training data." : "Off-peak: traffic is usually lighter.";
  }
  $("#time-btn").addEventListener("click", (ev) => { ev.stopPropagation(); togglePop(timePop, $("#time-btn")); });
  $$("#time-mode button").forEach((b) => b.addEventListener("click", () => {
    S.time.mode = b.dataset.m;
    if (S.time.mode === "at" && !S._timeTouched) Object.assign(S.time, nowInTz());
    syncTimeUI();
  }));
  $("#t-day").addEventListener("change", (e) => { S.time.day = +e.target.value; S._timeTouched = true; syncTimeUI(); });
  $("#t-time").addEventListener("change", (e) => {
    const [h, m] = (e.target.value || "09:00").split(":").map(Number);
    S.time.hour = h; S.time.minute = m; S._timeTouched = true; syncTimeUI();
  });
  $("#t-done").addEventListener("click", () => { togglePop(timePop, $("#time-btn"), false); conditionsChanged(); });

  function setVehicle(v) {
    S.vehicle = v;
    $$("#vehicle-seg button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.v === v)));
  }
  $$("#vehicle-seg button").forEach((b) => b.addEventListener("click", () => { setVehicle(b.dataset.v); conditionsChanged(); }));

  const WEATHER_ICON = { Clear: "i-sun", Rain: "i-rain", Fog: "i-fog" };
  function syncWeatherUI() {
    $$("#weather-seg button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.w === S.weather)));
    const live = S.weatherSource === "live" && S.live?.available;
    const temp = live && S.live.temperature_c != null ? ` ${Math.round(S.live.temperature_c)}°` : "";
    $("#weather-btn").innerHTML = `${live ? '<span class="live-dot" title="Live weather"></span>' : ""}${icon(WEATHER_ICON[S.weather])}<span id="weather-label">${S.weather}${temp}</span>${icon("i-chev", "ic sm")}`;
    if (S.live?.available) {
      $("#weather-live").textContent = `Live now: ${S.live.description}${S.live.temperature_c != null ? `, ${Math.round(S.live.temperature_c)}°C` : ""} (Open-Meteo). The model reads this as ${S.live.condition}.`;
      $("#weather-use-live").hidden = S.weatherSource === "live";
    } else {
      $("#weather-live").textContent = "Live weather is not available right now, so pick the conditions for the trip.";
      $("#weather-use-live").hidden = true;
    }
  }
  $("#weather-btn").addEventListener("click", (ev) => { ev.stopPropagation(); togglePop(weatherPop, $("#weather-btn")); });
  $$("#weather-seg button").forEach((b) => b.addEventListener("click", () => {
    S.weather = b.dataset.w; S.weatherSource = "manual"; syncWeatherUI(); conditionsChanged();
  }));
  $("#weather-use-live").addEventListener("click", () => {
    S.weather = S.live.condition; S.weatherSource = "live"; syncWeatherUI(); conditionsChanged();
  });

  document.addEventListener("click", (ev) => {
    if (!timePop.hidden && !timePop.contains(ev.target)) togglePop(timePop, $("#time-btn"), false) || (S.from && S.to && conditionsChanged());
    if (!weatherPop.hidden && !weatherPop.contains(ev.target)) togglePop(weatherPop, $("#weather-btn"), false);
  });

  let lastCondKey = "";
  function conditionsChanged() {
    syncTimeUI();
    const key = JSON.stringify(conditions());
    updateScenario();
    if (key === lastCondKey) return;
    lastCondKey = key;
    refreshTraffic();
    if (S.from && S.to) planTrip(); else saveUrl();
  }

  $("#reroll").addEventListener("click", () => {
    S.seed = S.seed >= 999 ? 1 : S.seed + 1;
    conditionsChanged();
    toast(`Traffic for another day (day ${S.seed})`);
  });
  $("#clear-incidents").addEventListener("click", () => { S.incidents = {}; onIncidentsChanged("All reports cleared"); });

  // ------------------------------------------------------------------ planning
  const routeLayer = L.layerGroup().addTo(map);
  const extLayer = L.layerGroup().addTo(map);
  let searchAnim = null;

  function clearPlan() {
    S.plan = null;
    resetExternal();
    routeLayer.clearLayers();
    clearSearchAnim();
    $("#results").hidden = true;
    $("#error").hidden = true;
    $("#empty").hidden = false;
  }

  function showError(msg) {
    $("#results").hidden = true;
    $("#empty").hidden = true;
    const e = $("#error");
    e.textContent = msg;
    e.hidden = false;
  }

  async function planTrip() {
    const seq = ++S.planSeq;
    saveUrl();
    $("#empty").hidden = true;
    $("#error").hidden = true;
    $("#results").hidden = false;
    $("#banner").hidden = true;
    $("#routes").innerHTML = '<div class="skeleton"></div><div class="skeleton" style="height:84px"></div>';
    $("#panel").classList.add("expanded");
    lastCondKey = JSON.stringify(conditions());
    let plan;
    try { plan = await api("plan", tripBody()); } catch (e) {
      if (seq === S.planSeq) showError(e.message);
      return;
    }
    if (seq !== S.planSeq) return;
    if (plan.error) { routeLayer.clearLayers(); showError(plan.error); return; }
    S.plan = plan;
    resetExternal();
    S.depart = null;
    S.explain = null;
    if (!plan.routes.find((r) => r.id === S.selected)) S.selected = "fastest";
    renderPlan(true);
  }

  function etaClass(r) {
    const s = r.traffic_share;
    if (s.High > 0.3) return "t-high";
    if (s.High + s.Medium > 0.45) return "t-med";
    return "t-low";
  }

  function arriveText(min) {
    const w = when();
    const t = Math.round(w.hour * 60 + w.minute + min);
    const day = Math.floor(t / 1440);
    return `Arrive ${fmtClock(Math.floor((t % 1440) / 60), t % 60)}${day ? " (next day)" : ""}`;
  }

  function strip(r) {
    const runs = [];
    for (const s of r.segments) {
      const c = segColor(s.seg, s.level);
      if (runs.length && runs[runs.length - 1].c === c) runs[runs.length - 1].m += s.m;
      else runs.push({ c, m: s.m });
    }
    const total = runs.reduce((a, b) => a + b.m, 0) || 1;
    return runs.map((x) => `<i style="width:${(x.m / total) * 100}%;background:${x.c}"></i>`).join("");
  }

  function renderPlan(fit) {
    const p = S.plan;
    const c = p.comparison;
    const banner = $("#banner");
    banner.hidden = false;
    if (!c.same_as_shortest && c.saved_min >= 0.5) {
      banner.className = "banner";
      banner.innerHTML = `${icon("i-check")}<span>ReRouter saves <b>${fmtMin(c.saved_min)}</b> (${Math.round(c.saved_pct)}%) over the shortest route${c.extra_km > 0.05 ? `, for ${fmtKm(c.extra_km)} more driving` : ""}.</span>`;
    } else {
      banner.className = "banner neutral";
      banner.innerHTML = `${icon("i-info")}<span>The shortest route is also the fastest for these conditions.</span>`;
    }
    $("#routes").innerHTML = p.routes.map((r) => `
      <button class="route${r.id === S.selected ? " selected" : ""}" data-id="${r.id}" role="listitem">
        <div class="route-top">
          <div class="eta ${etaClass(r)}">${fmtMin(r.minutes).replace(/(\d+)/g, "$1")}</div>
          <span class="badge${r.id === "fastest" ? " pick" : ""}">${esc(r.badge || r.label)}</span>
        </div>
        <div class="route-arrive">${arriveText(r.minutes)} · ${fmtKm(r.km)}${r.via ? ` · via ${esc(r.via)}` : ""}</div>
        <div class="route-context${r.id === "fastest" ? "" : " muted"}">${esc(r.context || "")}</div>
        <div class="strip" aria-hidden="true">${strip(r)}</div>
        <div class="risk">Chance of crawling below 25 km/h: <b>${pct(r.congestion_risk)}</b></div>
      </button>`).join("");
    $$(".route").forEach((b) => b.addEventListener("click", () => { S.selected = b.dataset.id; renderPlan(false); }));
    drawRoutes(fit);
    renderTab();
  }

  // ------------------------------------------------------------------ outside router comparison
  async function loadProviders() {
    let p;
    try { p = await api("external/providers"); } catch (_) { $("#ext").hidden = true; return; }
    S.providers = p;
    const sel = $("#ext-provider");
    sel.innerHTML = ["osrm", "tomtom"].map((k) =>
      `<option value="${k}"${k === p.default ? " selected" : ""}>${k === "osrm" ? "OSRM" : "TomTom"}${p[k].ready ? "" : " (needs key)"}</option>`).join("");
  }

  function resetExternal() {
    S.ext = null;
    extLayer.clearLayers();
    const body = $("#ext-body");
    if (body) { body.hidden = true; body.innerHTML = ""; }
    const sub = $("#ext-sub");
    if (sub) sub.textContent = "Ask a real routing service for the same trip.";
  }

  async function compareExternal() {
    if (!S.plan) return;
    const provider = $("#ext-provider").value || "auto";
    const body = $("#ext-body");
    const seq = S.planSeq;
    body.hidden = false;
    body.innerHTML = '<div class="skeleton" style="height:60px"></div>';
    $("#ext-go").disabled = true;
    let c;
    try { c = await api("external", tripBody({ provider, now: S.time.mode === "now" })); } catch (e) {
      c = { available: false, reason: e.message };
    } finally { $("#ext-go").disabled = false; }
    if (seq !== S.planSeq) return;
    S.ext = c;
    renderExternal();
  }

  function renderExternal() {
    const c = S.ext, body = $("#ext-body");
    extLayer.clearLayers();
    if (!c) return;
    body.hidden = false;
    if (!c.available) {
      $("#ext-sub").textContent = c.label ? `${c.label} is not available right now.` : "Not available right now.";
      body.innerHTML = c.setup
        ? `<p class="ext-note">TomTom compares against real traffic, and needs a free TomTom developer key. Create one, then start the server with <b>TOMTOM_API_KEY</b> set. OSRM works without a key.</p>`
        : `<p class="ext-note">${esc(c.reason || "The service did not answer.")} Your ReRouter routes still work from the downloaded map.</p>`;
      return;
    }
    const t = c.theirs, m = c.on_our_model, r = c.rerouter;
    $("#ext-sub").textContent = c.about;
    body.innerHTML = `
      <div class="ext-nums">
        <div class="ext-num theirs"><b>${fmtMin(t.minutes)}</b><span>${esc(c.traffic_aware ? `${c.label}, its traffic` : `${c.label}, empty roads`)}</span></div>
        <div class="ext-num"><b>${m.minutes == null ? "n/a" : fmtMin(m.minutes)}</b><span>Its route, our traffic</span></div>
        <div class="ext-num"><b>${r.minutes == null ? "n/a" : fmtMin(r.minutes)}</b><span>ReRouter's pick</span></div>
      </div>
      <ul class="ext-lines">${c.summary.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
      <div class="ext-legend"><i></i>${esc(c.label)} route on the map · ${fmtKm(t.km)}</div>`;
    L.polyline(t.coords, { renderer: altRenderer, color: "#ffffff", weight: 8, opacity: 0.9, interactive: false }).addTo(extLayer);
    L.polyline(t.coords, { renderer: altRenderer, color: "#7a3fd1", weight: 4, opacity: 0.95, dashArray: "8 8" })
      .bindTooltip(`${esc(c.label)}: ${fmtMin(t.minutes)}`, { sticky: true }).addTo(extLayer);
  }

  $("#ext-go").addEventListener("click", compareExternal);
  loadProviders();

  function drawRoutes(fit) {
    routeLayer.clearLayers();
    const p = S.plan;
    if (!p) return;
    for (const r of p.routes) {
      if (r.id === S.selected) continue;
      const line = r.segments.map((s) => s.coords);
      L.polyline(line, { renderer: altRenderer, color: "#ffffff", weight: 10, opacity: 0.95, interactive: false }).addTo(routeLayer);
      L.polyline(line, { renderer: altRenderer, color: "#8b95a4", weight: 6, opacity: 0.95 })
        .on("click", (ev) => { L.DomEvent.stopPropagation(ev); S.selected = r.id; renderPlan(false); })
        .bindTooltip(`${fmtMin(r.minutes)} · ${esc(r.label)}`, { sticky: true })
        .addTo(routeLayer);
    }
    const r = p.routes.find((x) => x.id === S.selected);
    const all = r.segments.map((s) => s.coords);
    L.polyline(all, { renderer: routeRenderer, color: "#14181f", weight: 11, opacity: 0.55, interactive: false }).addTo(routeLayer);
    L.polyline(all, { renderer: routeRenderer, color: "#ffffff", weight: 8.5, opacity: 1, interactive: false }).addTo(routeLayer);
    // traffic colours along the chosen route, merged into runs
    let run = null;
    const flush = () => {
      if (run) L.polyline(run.pts, { renderer: routeRenderer, color: run.c, weight: 6, opacity: 1, lineCap: "round" })
        .on("click", (ev) => { L.DomEvent.stopPropagation(ev); openRoad(run_seg(ev.latlng, r), ev.latlng); }).addTo(routeLayer);
    };
    for (const s of r.segments) {
      const c = segColor(s.seg, s.level);
      if (run && run.c === c) run.pts.push(...s.coords.slice(1));
      else { flush(); run = { c, pts: s.coords.slice() }; }
    }
    flush();
    if (fit) {
      const b = L.latLngBounds(p.routes.flatMap((x) => x.segments.flatMap((s) => s.coords)));
      map.flyToBounds(b, { paddingTopLeft: [window.innerWidth > 860 ? 440 : 30, 70], paddingBottomRight: [40, window.innerWidth > 860 ? 70 : window.innerHeight * 0.48], duration: 0.7 });
    }
  }

  function run_seg(ll, r) {
    const p = map.latLngToLayerPoint(ll);
    let best = r.segments[0].seg, bestD = Infinity;
    for (const s of r.segments) for (let i = 1; i < s.coords.length; i++) {
      const d = L.LineUtil.pointToSegmentDistance(p, map.latLngToLayerPoint(s.coords[i - 1]), map.latLngToLayerPoint(s.coords[i]));
      if (d < bestD) { bestD = d; best = s.seg; }
    }
    return best;
  }

  // ------------------------------------------------------------------ tabs
  $$(".tab").forEach((t) => t.addEventListener("click", () => {
    S.tab = t.dataset.tab;
    $$(".tab").forEach((x) => { x.classList.toggle("active", x === t); x.setAttribute("aria-selected", String(x === t)); });
    renderTab();
  }));

  function renderTab() {
    $("#tab-steps").hidden = S.tab !== "steps";
    $("#tab-leave").hidden = S.tab !== "leave";
    $("#tab-why").hidden = S.tab !== "why";
    if (S.tab !== "why") clearSearchAnim();
    if (!S.plan) return;
    if (S.tab === "steps") renderSteps();
    if (S.tab === "leave") renderLeave();
    if (S.tab === "why") renderWhy();
  }

  const TURN_ICON = { depart: "i-t-depart", arrive: "i-t-arrive", straight: "i-t-straight", left: "i-t-left", right: "i-t-right",
    "slight-left": "i-t-slight-left", "slight-right": "i-t-slight-right", uturn: "i-t-uturn" };
  let stepMarker = null;

  function renderSteps() {
    const r = S.plan.routes.find((x) => x.id === S.selected);
    const el = $("#tab-steps");
    el.innerHTML = `<div class="steps-sum">${r.steps.length - 1} steps · ${fmtKm(r.km)} · ${fmtMin(r.minutes)}</div>
      <ol class="steps">${r.steps.map((s, i) => `
        <li class="step${s.kind === "arrive" ? " arrive" : ""}" data-i="${i}">
          <span class="turn">${icon(TURN_ICON[s.kind] || "i-t-straight")}</span>
          <span class="step-text">${esc(s.text).replace(esc(s.road), `<b>${esc(s.road)}</b>`)}</span>
          <span class="step-meta">${s.m ? `${fmtM(s.m)}<br>${fmtMin(s.s / 60)}` : esc(S.to?.name || "")}</span>
        </li>`).join("")}</ol>`;
    $$(".step", el).forEach((li) => {
      const s = r.steps[+li.dataset.i];
      li.addEventListener("mouseenter", () => {
        if (stepMarker) map.removeLayer(stepMarker);
        stepMarker = L.circleMarker([s.lat, s.lon], { radius: 9, color: "#14181f", weight: 3, fillColor: "#fff", fillOpacity: 1, pane: "search" }).addTo(map);
      });
      li.addEventListener("mouseleave", () => { if (stepMarker) { map.removeLayer(stepMarker); stepMarker = null; } });
      li.addEventListener("click", () => map.flyTo([s.lat, s.lon], 16, { duration: 0.6 }));
    });
  }

  let leaveChart = null;
  async function renderLeave() {
    const head = $("#leave-head");
    if (!S.depart) {
      head.innerHTML = '<div class="skeleton" style="height:56px"></div>';
      const seq = S.planSeq;
      try { S.depart = await api("departure", tripBody({ before: 1, after: 3 })); } catch (e) { head.textContent = e.message; return; }
      if (seq !== S.planSeq || S.tab !== "leave") return;
    }
    const d = S.depart;
    const w = when();
    const best = d.best;
    const saving = best ? d.desired.minutes - best.minutes : 0;
    if (best && best.hour !== d.desired.hour && saving >= 1) {
      head.innerHTML = `<h3>Leave at ${fmtClock(best.hour)} to save about ${fmtMin(saving)}</h3>
        <p>A typical ${fmtClock(d.desired.hour)} departure takes ${fmtMin(d.desired.minutes)}; ${fmtClock(best.hour)} takes ${fmtMin(best.minutes)}.</p>
        <button class="btn small" id="plan-best">${icon("i-clock", "ic sm")}Plan for ${fmtClock(best.hour)}</button>`;
      $("#plan-best").addEventListener("click", () => {
        S.time = { mode: "at", day: w.day, hour: best.hour, minute: 0 };
        S._timeTouched = true;
        conditionsChanged();
      });
    } else {
      head.innerHTML = `<h3>${S.time.mode === "now" ? "Now" : fmtClock(d.desired.hour)} is a good time to leave</h3>
        <p>No hour between ${fmtClock(d.window[0])} and ${fmtClock(d.window[d.window.length - 1])} is meaningfully quicker. A typical trip takes ${fmtMin(d.desired.minutes)}.</p>`;
    }
    const win = new Set(d.window);
    const colors = d.curve.map((_, h) => (best && h === best.hour ? "#17a05d" : h === d.desired.hour ? "#14181f" : win.has(h) ? "#9aa5b4" : "#dde1e7"));
    const data = { labels: d.curve.map((_, h) => fmtHour(h)), datasets: [{ data: d.curve.map((m) => (m == null ? null : +m.toFixed(1))), backgroundColor: colors, borderRadius: 3, barPercentage: 0.85, categoryPercentage: 0.95 }] };
    if (leaveChart) leaveChart.destroy();
    leaveChart = new Chart($("#leave-chart"), {
      type: "bar", data,
      options: {
        responsive: true, maintainAspectRatio: false, animation: { duration: 250 },
        plugins: { legend: { display: false }, tooltip: { callbacks: { title: (it) => `Leave at ${fmtClock(it[0].dataIndex)}`, label: (it) => `About ${fmtMin(it.raw)}` } } },
        scales: {
          x: { grid: { display: false }, ticks: { color: "#7a8494", maxRotation: 0, autoSkip: true, maxTicksLimit: 8, font: { size: 11 } } },
          y: { beginAtZero: false, grid: { color: "#eef0f3" }, ticks: { color: "#7a8494", font: { size: 11 }, callback: (v) => `${v}m` } },
        },
      },
    });
  }

  async function renderWhy() {
    const el = $("#tab-why");
    if (!S.explain) {
      el.innerHTML = '<div class="skeleton"></div>';
      const seq = S.planSeq;
      try { S.explain = await api("explain", tripBody()); } catch (e) { el.textContent = e.message; return; }
      if (seq !== S.planSeq || S.tab !== "why") return;
    }
    const x = S.explain;
    const r = S.plan.routes.find((q) => q.id === "fastest");
    const base = x.base_speed;
    const factors = LEVELS.map((l) => `
      <div class="factor-row"><span class="lv" style="--c:${COLORS[l]}">${l}</span>
      <div class="bar"><i style="width:${Math.min(100, x.factors[l] * 100)}%;background:${COLORS[l]}"></i></div>
      <span style="text-align:right">× ${x.factors[l].toFixed(2)} · ${(base * x.factors[l]).toFixed(0)} km/h</span></div>`).join("");
    const roads = x.roads.map((rd) => `<tr><td>${esc(rd.name)}</td><td><span class="lv" style="--c:${COLORS[rd.level]}">${rd.level}</span></td>
      <td class="num">${Math.round(rd.free_flow)}</td><td class="num">${Math.round(rd.kmh)}</td></tr>`).join("");
    const saved = x.dijkstra.settled ? Math.round((1 - x.astar.settled / x.dijkstra.settled) * 100) : 0;
    el.innerHTML = `
      <div class="why-block"><h4>1 · How traffic and ${esc(S.weather.toLowerCase())} slow a road</h4>
        <p>The regression predicts ${base.toFixed(1)} km/h on an open road in clear weather. Each road's speed is its free-flow speed times this factor.</p>
        ${factors}</div>
      <div class="why-block"><h4>2 · Roads on the ReRouter pick</h4>
        <p>Free-flow speed from the speed limit or road type, then the ML factor for today's simulated traffic.</p>
        <table class="mini-table"><thead><tr><th>Road</th><th>Traffic</th><th class="num">Free</th><th class="num">Now</th></tr></thead><tbody>${roads}</tbody></table></div>
      <div class="why-block"><h4>3 · Finding the quickest chain of roads</h4>
        <p>${x.graph.junctions.toLocaleString()} junctions and ${x.graph.directed_edges.toLocaleString()} directed road pieces. A* uses straight-line distance at ${Math.round(x.astar.vmax_kmh)} km/h as a lower bound, so it never overestimates and still finds the best route.</p>
        <div class="algo">
          <div><div class="k">Dijkstra explored</div><div class="v">${x.dijkstra.settled.toLocaleString()}</div><div class="k">junctions · ${x.dijkstra.ms} ms</div></div>
          <div><div class="k">A* explored</div><div class="v">${x.astar.settled.toLocaleString()}</div><div class="k">junctions · ${x.astar.ms} ms (${saved}% fewer)</div></div>
        </div>
        ${x.agree ? `<div class="agree">${icon("i-check", "ic sm")}Dijkstra, A* and SciPy all give ${fmtMin(x.dijkstra.minutes)}</div>` : `<div class="error">The three methods disagree. Please report this.</div>`}
        <div style="margin-top:8px"><button class="btn small" id="anim-search">${icon("i-play", "ic sm")}Show the search on the map</button></div></div>
      <div class="why-block"><h4>4 · Congestion risk</h4>
        <p>The logistic regression (recall ${pct(S.info.model.recall)}) estimates a <b>${pct(r.congestion_risk)}</b> chance that this trip crawls below 25 km/h, given the route's traffic mix, the hour, the day and the vehicle.</p></div>`;
    $("#anim-search").addEventListener("click", () => animateSearch(x));
  }

  function clearSearchAnim() {
    if (searchAnim) { cancelAnimationFrame(searchAnim.raf); map.removeLayer(searchAnim.layer); searchAnim = null; }
  }

  function animateSearch(x) {
    clearSearchAnim();
    const layer = L.layerGroup().addTo(map);
    const dj = x.dijkstra.points, as = x.astar.points;
    searchAnim = { layer, raf: 0 };
    const frames = 90;
    let f = 0;
    const step = () => {
      const a = Math.floor((dj.length * f) / frames), b = Math.floor((dj.length * (f + 1)) / frames);
      for (let i = a; i < b; i++) L.circleMarker(dj[i], { renderer: searchRenderer, radius: 2.2, stroke: false, fillColor: "#1f5fd6", fillOpacity: 0.35 }).addTo(layer);
      const c = Math.floor((as.length * f) / frames), d = Math.floor((as.length * (f + 1)) / frames);
      for (let i = c; i < d; i++) L.circleMarker(as[i], { renderer: searchRenderer, radius: 2.6, stroke: false, fillColor: "#17a05d", fillOpacity: 0.8 }).addTo(layer);
      f += 1;
      if (f < frames && searchAnim) searchAnim.raf = requestAnimationFrame(step);
      else toast("Blue: junctions Dijkstra explored. Green: the ones A* needed.");
    };
    searchAnim.raf = requestAnimationFrame(step);
  }

  // ------------------------------------------------------------------ map tools
  $("#tool-traffic").addEventListener("click", (ev) => {
    S.trafficOn = !S.trafficOn;
    ev.currentTarget.setAttribute("aria-pressed", String(S.trafficOn));
    if (S.trafficOn) drawTraffic(); else traffic.layer.clearLayers();
  });
  $("#tool-locate").addEventListener("click", () => locate(S.from ? (S.to ? "from" : "to") : "from"));
  $("#tool-share").addEventListener("click", async () => {
    saveUrl();
    try { await navigator.clipboard.writeText(location.href); toast("Link to this trip copied"); } catch (_) { toast("Copy the address bar to share this trip"); }
  });
  $("#sheet-handle").addEventListener("click", () => $("#panel").classList.toggle("expanded"));
  $("#about-btn").addEventListener("click", () => $("#about").showModal());

  // ------------------------------------------------------------------ URL state
  const enc = (p) => `${p.lat.toFixed(5)},${p.lon.toFixed(5)},${p.name}`;
  function dec(s) {
    if (!s) return null;
    const [lat, lon, ...rest] = s.split(",");
    if (!isFinite(+lat) || !isFinite(+lon)) return null;
    return { lat: +lat, lon: +lon, name: rest.join(",") || "Dropped pin" };
  }
  function saveUrl() {
    const q = new URLSearchParams();
    if (S.from) q.set("from", enc(S.from));
    if (S.to) q.set("to", enc(S.to));
    if (S.time.mode === "at") q.set("t", `${S.time.day}-${String(S.time.hour).padStart(2, "0")}${String(S.time.minute).padStart(2, "0")}`);
    if (S.weatherSource === "manual") q.set("w", S.weather);
    if (S.vehicle !== "Car") q.set("v", S.vehicle);
    if (S.seed !== 1) q.set("day", S.seed);
    const inc = Object.entries(S.incidents).map(([k, v]) => `${k}:${v}`).join(".");
    if (inc) q.set("inc", inc);
    const s = q.toString();
    history.replaceState(null, "", s ? `?${s}` : location.pathname);
  }
  function loadUrl() {
    const q = new URLSearchParams(location.search);
    S.from = dec(q.get("from"));
    S.to = dec(q.get("to"));
    const t = q.get("t");
    if (t && /^\d-\d{4}$/.test(t)) {
      S.time = { mode: "at", day: +t[0] % 7, hour: Math.min(23, +t.slice(2, 4)), minute: Math.min(59, +t.slice(4, 6)) };
      S._timeTouched = true;
    }
    const w = q.get("w");
    if (["Clear", "Rain", "Fog"].includes(w)) { S.weather = w; S.weatherSource = "manual"; S._weatherFromUrl = true; }
    const v = q.get("v");
    if (["Car", "Two-wheeler", "Bus"].includes(v)) S.vehicle = v;
    const seed = +q.get("day");
    if (seed >= 1 && seed <= 100000) S.seed = Math.floor(seed);
    for (const part of (q.get("inc") || "").split(".")) {
      const [k, kind] = part.split(":");
      if (/^\d+$/.test(k) && ["jam", "closed"].includes(kind)) S.incidents[k] = kind;
    }
  }

  // ------------------------------------------------------------------ start
  async function start() {
    loadUrl();
    setVehicle(S.vehicle);
    let info;
    try { info = await api("info"); } catch (e) {
      if (e.status === 503) {
        $("#setup").hidden = false;
        $("#setup-detail").textContent = e.data?.detail || e.message;
        $("#region-name").textContent = "Road network not downloaded";
      } else {
        $("#region-name").textContent = "Server not reachable";
        showError(`Could not reach the ReRouter server: ${e.message}`);
      }
      map.setView([30.7, 76.75], 11);
      return;
    }
    S.info = info;
    S.tz = info.region.timezone || S.tz;
    $("#region-name").textContent = `${info.region.name} · ${info.network.road_km.toLocaleString()} km of real roads`;
    $("#attribution").textContent = info.attribution || "Road data © OpenStreetMap contributors";
    const [s, w, n, e] = info.bbox;
    map.setMaxBounds(L.latLngBounds([s - 0.3, w - 0.3], [n + 0.3, e + 0.3]));
    map.setView(info.region.center, info.region.zoom || 12);
    $("#about-stats").textContent = `This map: ${info.network.junctions.toLocaleString()} junctions, ${info.network.segments.toLocaleString()} road segments, ${info.network.road_km.toLocaleString()} km, ${info.network.one_way_segments.toLocaleString()} one-way, ${info.network.places.toLocaleString()} named places. Speed model R² ${info.model.r2.toFixed(2)}, congestion classifier recall ${info.model.recall.toFixed(2)}. Downloaded ${info.fetched_at ? new Date(info.fetched_at).toLocaleDateString() : ""}.`;
    renderQuick();
    syncTimeUI();
    syncWeatherUI();
    setInput("from"); setInput("to");
    placeMarker("from"); placeMarker("to");

    // live weather unless the link fixed it
    api("weather").then((wx) => {
      S.live = wx;
      if (wx.available && !S._weatherFromUrl) { S.weather = wx.condition; S.weatherSource = "live"; }
      syncWeatherUI();
      conditionsChanged();
    }).catch(() => { S.live = { available: false }; syncWeatherUI(); });

    try { await loadMainRoads(); } catch (_) { /* map still works without the layer */ }
    await ensureIncidentMids();
    drawIncidents();
    lastCondKey = "";
    conditionsChanged();
    if (!S.from && window.innerWidth > 860) inputs.from.focus();
  }

  // keep "now" fresh: replan when the minute rolls past the hour
  setInterval(() => {
    if (S.time.mode !== "now" || !S.info) return;
    syncTimeUI();
    const key = JSON.stringify(conditions());
    if (key !== lastCondKey) conditionsChanged();
  }, 60000);

  start();
})();
