/* Hindsight page. Every number is computed here from the JSON files in data/. */
(function () {
  "use strict";
  var esc = Charts.esc;
  var REGIONS = ["Africa", "Asia", "Europe", "North America", "South America", "Oceania", "Antarctica"];
  var DEFAULT_PLACE = "london";
  var D = {}; // loaded data
  var S = { place: null, run: null, showAll: false, sortKey: "name", sortDir: 1, overDay: 1, query: "" };
  var $ = function (id) { return document.getElementById(id); };

  function fmt(n, d) { if (n === null || n === undefined || !isFinite(n)) { return "n/a"; }
    d = d === undefined ? 2 : d; var k = Math.pow(10, d);
    return (Math.round((Math.abs(n) + 1e-9) * k) / k * (n < 0 ? -1 : 1)).toFixed(d); }
  function sgn(n, d) { return (n > 0 ? "+" : n < 0 ? "−" : "") + fmt(Math.abs(n), d); }
  function utc(s) { return s.slice(0, 16).replace("T", " ") + " UTC"; }
  function runLabel(r) { return r.slice(0, 4) + "-" + r.slice(4, 6) + "-" + r.slice(6, 8) + " " + r.slice(8, 10) + ":00 UTC"; }
  function short(h) { return h.length > 12 ? h.slice(0, 6) + "…" + h.slice(-4) : h; }
  function shortHash(h) { return h.slice(0, 8) + "…" + h.slice(-4); }
  function getJSON(path) {
    return fetch(path, { cache: "no-cache" }).then(function (r) { if (!r.ok) { throw new Error(path + " " + r.status); } return r.json(); });
  }
  function getText(path) {
    return fetch(path, { cache: "no-cache" }).then(function (r) { if (!r.ok) { throw new Error(path + " " + r.status); } return r.text(); });
  }
  function pair(z, i) { return '<span class="zeus">' + fmt(z) + "</span> / " + fmt(i); }
  function dayLabel(lead_day, runs, hours, partial) {
    return "Day " + lead_day + (partial ? " <small>(partial)</small>" : "") + "<small class=\"sub\">" + plural(runs, "run", "runs") + ", " + hours + " h</small>";
  }
  function defaultRun() {
    var best = D.runIds[D.runIds.length - 1], bh = -1;
    D.runIds.forEach(function (id) { var h = D.runs[id].scoring.scored_hours_max_over_places; if (h >= bh) { bh = h; best = id; } });
    return best;
  }
  function plural(n, one, many) { return n + " " + (n === 1 ? one : many); }

  /* ---------- loading ---------- */
  function load() {
    var base = Promise.all([
      getJSON("data/places.json"), getJSON("data/summary.json"), getJSON("data/runs.json"),
      getText("data/commitments/index.jsonl")
    ]).then(function (r) {
      D.places = r[0].places; D.summary = r[1]; D.runs = r[2].runs;
      D.runIds = D.summary.runs.slice();
      D.snaps = r[3].split("\n").filter(Boolean).map(function (l) { return JSON.parse(l); });
      D.byId = {}; D.places.forEach(function (p) { D.byId[p.id] = p; });
    });
    return base.then(function () {
      D.scores = {}; D.observed = {}; D.points = {};
      var jobs = [];
      D.places.forEach(function (p) {
        jobs.push(getJSON("data/scores/" + p.id + ".json").then(function (j) { D.scores[p.id] = j; }));
        jobs.push(getJSON("data/observed/" + p.id + ".json").then(function (j) { D.observed[p.id] = j; }));
      });
      D.runIds.forEach(function (id) { jobs.push(getJSON("data/points/" + id + ".json").then(function (j) { D.points[id] = j; })); });
      return Promise.all(jobs);
    });
  }

  /* ---------- derived numbers ---------- */
  function eraEnd() {
    var best = "";
    D.runIds.forEach(function (id) { var t = D.runs[id].scoring.last_observed_hour_utc; if (t > best) { best = t; } });
    return best;
  }
  function obsAt(place, t16) {
    var o = D.observed[place];
    var i = o.times_utc.indexOf(t16);
    return i < 0 ? null : o.temperature_2m[i];
  }
  /* lead hour 0 for a place: error at the model start hour over every run with an observation */
  function leadZero(place) {
    var off = D.scores[place].offset_from_era5_early_c, z = 0, f = 0, zd = 0, fd = 0, n = 0, zc = 0, tie = 0;
    D.runIds.forEach(function (id) {
      var pt = D.points[id], o = obsAt(place, pt.model_start_utc.slice(0, 16));
      var zv = pt.zeus[place][0], iv = pt.ifs[place][0];
      if (o === null || zv === null || iv === null) { return; }
      var ze = Math.abs(zv - o), ie = Math.abs(iv - o);
      z += ze; f += ie; zd += Math.abs(zv - o - off.zeus); fd += Math.abs(iv - o - off.ifs); n++;
      if (ze < ie) { zc++; } else if (ze === ie) { tie++; }
    });
    return n ? { runs: n, hours: n, zeus: z / n, ifs: f / n, zeusDeb: zd / n, ifsDeb: fd / n, zeusCloser: zc / n } : null;
  }
  /* mean over the common run set, by lead day */
  function commonSet(place) {
    var set = {}; D.summary.common_run_set.runs.forEach(function (r) { set[r] = true; });
    var by = {};
    D.scores[place].runs.forEach(function (r) {
      if (!set[r.run]) { return; }
      r.lead_days.forEach(function (d) {
        var b = by[d.lead_day] || (by[d.lead_day] = { hours: 0, z: 0, i: 0, zd: 0, id: 0 });
        b.hours += d.hours; b.z += d.hours * d.zeus_mae_c; b.i += d.hours * d.ifs_mae_c;
        b.zd += d.hours * d.zeus_mae_debiased_c; b.id += d.hours * d.ifs_mae_debiased_c;
      });
    });
    var out = [];
    for (var k = 1; k <= D.summary.common_run_set.through_lead_day; k++) {
      var b = by[k];
      if (b && b.hours) { out.push({ day: k, hours: b.hours, zeus: b.z / b.hours, ifs: b.i / b.hours, zeusDeb: b.zd / b.hours, ifsDeb: b.id / b.hours }); }
    }
    return out;
  }

  /* ---------- masthead ---------- */
  function renderStatus() {
    var ids = D.runIds;
    $("status").textContent = "Forecasts from subnet 18 (Zeus); commitments read through the subnet 19 RPC and the archive node. " + plural(ids.length, "run", "runs") + " scored on " + utc(D.summary.generated_at_utc) + ", model starts " + runLabel(ids[0]) + " to " + runLabel(ids[ids.length - 1]) +
      ". ERA5 observations in the files end " + utc(eraEnd()) + ". Data are published about a week after each run.";
    $("place-count").textContent = D.places.length + " preset places";
  }

  /* ---------- picker and map ---------- */
  function placeLabel(p) { return p.name + ", " + p.country; }
  function matches(p, q) {
    if (!q) { return true; }
    q = q.toLowerCase();
    return (p.name + " " + p.country + " " + p.continent).toLowerCase().indexOf(q) >= 0;
  }
  function renderGroups() {
    var html = "", n = 0;
    REGIONS.forEach(function (rg) {
      var list = D.places.filter(function (p) { return p.continent === rg && matches(p, S.query); });
      if (!list.length) { return; }
      n += list.length;
      html += '<div class="region"><h3>' + esc(rg) + '</h3><ul class="place-list">' + list.map(function (p) {
        return '<li><button type="button" data-place="' + p.id + '"' + (p.id === S.place ? ' aria-current="true"' : "") + ">" + esc(p.name) + "</button></li>";
      }).join("") + "</ul></div>";
    });
    $("place-groups").innerHTML = n ? html : '<p class="no-match">No place matches this search.</p>';
    $("q-count").textContent = plural(n, "place", "places") + " listed";
  }
  function renderMap() {
    var el = $("map"), W = Math.max(280, Math.floor(el.clientWidth || 600)), H = Math.round(W / 2);
    var L = 22, T = 6, R = 6, B = 16;
    var pw = W - L - R, ph = H - T - B;
    function X(lon) { return L + (lon + 180) / 360 * pw; }
    function Y(lat) { return T + (90 - lat) / 180 * ph; }
    var g = "";
    [-60, -30, 30, 60].forEach(function (la) { g += '<line class="grid" x1="' + L + '" x2="' + (W - R) + '" y1="' + Y(la) + '" y2="' + Y(la) + '"/><text x="' + (L - 3) + '" y="' + (Y(la) + 3) + '" text-anchor="end">' + la + "</text>"; });
    g += '<line class="eq" x1="' + L + '" x2="' + (W - R) + '" y1="' + Y(0) + '" y2="' + Y(0) + '"/><text x="' + (L - 3) + '" y="' + (Y(0) + 3) + '" text-anchor="end">0</text>';
    [-150, -120, -90, -60, -30, 0, 30, 60, 90, 120, 150].forEach(function (lo) {
      g += '<line class="grid" x1="' + X(lo) + '" x2="' + X(lo) + '" y1="' + T + '" y2="' + (T + ph) + '"/>';
      if (W >= 420 || lo % 60 === 0) { g += '<text x="' + X(lo) + '" y="' + (T + ph + 11) + '" text-anchor="middle">' + lo + "</text>"; }
    });
    g += '<rect class="frame" x="' + L + '" y="' + T + '" width="' + pw + '" height="' + ph + '"/>';
    var sel = "";
    D.places.forEach(function (p) {
      var x = X(p.longitude).toFixed(1), y = Y(p.latitude).toFixed(1), cur = p.id === S.place;
      g += '<a href="?place=' + p.id + '" data-place="' + p.id + '" tabindex="-1" aria-label="' + esc(placeLabel(p)) + '"' + (cur ? ' aria-current="true"' : "") + '><title>' + esc(placeLabel(p)) +
        '</title><circle class="hit" cx="' + x + '" cy="' + y + '" r="10"/><circle class="dot" cx="' + x + '" cy="' + y + '" r="' + (cur ? 5 : 3.5) + '"/></a>';
      if (cur) {
        var right = +x < W - 90;
        sel = '<text class="lbl" x="' + (right ? +x + 9 : +x - 9) + '" y="' + (+y + 4) + '" text-anchor="' + (right ? "start" : "end") + '">' + esc(p.name) + "</text>";
      }
    });
    el.innerHTML = '<svg class="map" viewBox="0 0 ' + W + " " + H + '" width="' + W + '" height="' + H + '" role="group" aria-label="Map of the preset places">' + g + sel + "</svg>";
  }

  /* ---------- place panel ---------- */
  function rowsFor(place) {
    var sc = D.scores[place];
    return sc.by_lead_day.filter(function (r) { return S.showAll || r.shown_by_default; });
  }
  function leadTable(place, lz) {
    var sc = D.scores[place], rows = rowsFor(place), hidden = sc.by_lead_day.filter(function (r) { return !r.shown_by_default; }).length;
    var h = '<div class="scroll" role="region" tabindex="0" aria-label="Error by lead day, scrollable table"><table class="pairs"><caption>Mean absolute error against ERA5 in degrees Celsius, Zeus and IFS side by side. Debiased: the constant offset of each model over lead hours 0 to 5 removed.</caption><thead><tr>' +
      '<th class="l" scope="col">Lead</th><th scope="col">MAE (°C)<span class="sub"><span class="zeus">Zeus</span> / IFS</span></th>' +
      '<th scope="col">Debiased MAE (°C)<span class="sub"><span class="zeus">Zeus</span> / IFS</span></th><th scope="col">Hours Zeus closer</th></tr></thead><tbody>';
    if (lz) {
      h += '<tr class="h0"><th scope="row">Lead hour 0<small class="sub">' + plural(lz.runs, "run", "runs") + ", " + lz.hours + " h</small></th><td>" + pair(lz.zeus, lz.ifs) + "</td><td>" + pair(lz.zeusDeb, lz.ifsDeb) + "</td><td>" + Math.round(lz.zeusCloser * 100) + "%</td></tr>";
    }
    rows.forEach(function (r) {
      h += '<tr><th scope="row">' + dayLabel(r.lead_day, r.runs, r.hours, !r.complete_days) + "</th><td>" + pair(r.zeus_mae_c, r.ifs_mae_c) + "</td><td>" + pair(r.zeus_mae_debiased_c, r.ifs_mae_debiased_c) + "</td><td>" + Math.round(r.zeus_closer_share * 100) + "%</td></tr>";
    });
    h += "</tbody></table></div>";
    h += '<p class="table-note">"Partial" means some hours of that lead day have no ERA5 value yet. Each row pools the runs that reach it, so rows rest on different runs and different weather; the table below uses the same runs for every day.</p>';
    if (hidden || S.showAll) {
      h += '<p><button type="button" id="toggle-rows">' + (S.showAll ? "Hide" : "Show") + " lead days with fewer than " + D.summary.min_runs_shown_by_default + " runs</button></p>";
    }
    return h;
  }
  function leadChart(place, lz, width) {
    var rows = rowsFor(place), z = [], f = [], z0 = [], f0 = [], ticks = [];
    if (lz) { z0.push([0, lz.zeus]); f0.push([0, lz.ifs]); ticks.push({ v: 0, l1: "h0", l2: plural(lz.runs, "run", "runs") }); }
    rows.forEach(function (r) {
      z.push([r.lead_day, r.zeus_mae_c]); f.push([r.lead_day, r.ifs_mae_c]);
      ticks.push({ v: r.lead_day, l1: "day " + r.lead_day, l2: plural(r.runs, "run", "runs") });
    });
    var last = rows.length ? rows[rows.length - 1].lead_day : 1;
    var parts = rows.map(function (r) { return "Day " + r.lead_day + ": Zeus " + fmt(r.zeus_mae_c) + ", IFS " + fmt(r.ifs_mae_c); });
    var label = "Mean absolute error in degrees Celsius by lead. " + (lz ? "Lead hour 0: Zeus " + fmt(lz.zeus) + ", IFS " + fmt(lz.ifs) + ". " : "") + parts.join("; ") + ". Lead hour 0 is a single hour and is drawn apart from the lead-day line.";
    var c = Charts.lineChart({ width: width, height: 260, twoLine: true, xDomain: [-0.4, last + 0.4], yZero: true, xTicks: ticks,
      series: [{ cls: "ifs", pts: f, markers: true }, { cls: "zeus", pts: z, markers: true }, { cls: "ifs", pts: f0, markers: true, noline: true }, { cls: "zeus", pts: z0, markers: true, noline: true }], yUnit: "°C", label: label });
    return { html: c.svg, label: label };
  }
  function commonTable(place) {
    var rows = commonSet(place), cs = D.summary.common_run_set, nr = cs.runs.length;
    var h = '<div class="scroll" role="region" tabindex="0" aria-label="Same runs for every lead day, scrollable table"><table class="pairs"><caption>Same ' + nr + " runs for every lead day (" + runLabel(cs.runs[0]) + " to " + runLabel(cs.runs[nr - 1]) + "). MAE in degrees Celsius, Zeus and IFS side by side.</caption>" +
      '<thead><tr><th class="l" scope="col">Lead</th><th scope="col">MAE (°C)<span class="sub"><span class="zeus">Zeus</span> / IFS</span></th><th scope="col">Debiased MAE (°C)<span class="sub"><span class="zeus">Zeus</span> / IFS</span></th></tr></thead><tbody>';
    rows.forEach(function (r) {
      h += '<tr><th scope="row">Day ' + r.day + (r.hours < 24 * nr ? " <small>(partial)</small>" : "") + '<small class="sub">' + r.hours + " h</small></th><td>" + pair(r.zeus, r.ifs) + "</td><td>" + pair(r.zeusDeb, r.ifsDeb) + "</td></tr>";
    });
    return h + "</tbody></table></div>";
  }

  /* hourly series for the chosen run */
  function hourly(place, run) {
    var pt = D.points[run], start = Date.parse(pt.model_start_utc), o = D.observed[place], idx = {};
    o.times_utc.forEach(function (t, i) { idx[t] = i; });
    var out = [], lastObs = -1;
    for (var h = 0; h < pt.zeus[place].length; h++) {
      var t = new Date(start + h * 3600000).toISOString().slice(0, 16), i = idx[t];
      var ov = i === undefined ? null : o.temperature_2m[i];
      if (ov !== null) { lastObs = h; }
      out.push({ h: h, t: t, obs: ov, zeus: pt.zeus[place][h], ifs: pt.ifs[place][h] });
    }
    return { rows: out, lastObs: lastObs };
  }
  function hourlyStats(rows) {
    var n = 0, z = 0, f = 0;
    rows.forEach(function (r) { if (r.obs !== null && r.zeus !== null && r.ifs !== null) { n++; z += Math.abs(r.zeus - r.obs); f += Math.abs(r.ifs - r.obs); } });
    return { n: n, zeus: n ? z / n : null, ifs: n ? f / n : null };
  }
  var cur = null; // current hourly chart geometry
  function renderHourly(place, run, width) {
    var hr = hourly(place, run), st = hourlyStats(hr.rows), rows = hr.rows;
    var series = function (key) { return rows.map(function (r) { return [r.h, r[key]]; }); };
    var ticks = [];
    for (var h = 0; h < rows.length; h += 48) {
      var t = rows[h].t;
      ticks.push({ v: h, l1: t.slice(5, 10), l2: t.slice(11, 16) });
    }
    var marks = hr.lastObs >= 0 && hr.lastObs < rows.length - 1 ? [{ x: hr.lastObs, label: "ERA5 ends" }] : [];
    var label = "Hourly 2 m temperature in degrees Celsius for the run starting " + runLabel(run) + " at " + placeLabel(D.byId[place]) + ": observed, Zeus and IFS. " +
      (st.n ? "Over " + st.n + " hours with all three values, mean absolute error is " + fmt(st.zeus) + " for Zeus and " + fmt(st.ifs) + " for IFS. " : "No hour has all three values. ") +
      (hr.lastObs >= 0 ? "ERA5 values end at " + utc(rows[hr.lastObs].t) + "." : "No ERA5 values yet.") + ifsEnd(rows);
    var c = Charts.lineChart({ width: width, height: 300, twoLine: true, yUnit: "°C", xDomain: [0, rows.length - 1], xTicks: ticks, marks: marks,
      series: [{ cls: "ifs", pts: series("ifs") }, { cls: "zeus", pts: series("zeus") }, { cls: "obs", pts: series("obs") }],
      label: label, attrs: ' tabindex="0" aria-describedby="readout"' });
    cur = { c: c, rows: rows, idx: null };
    return { svg: c.svg, summary: label, rows: rows };
  }
  function ifsEnd(rows) {
    var last = -1;
    rows.forEach(function (r) { if (r.ifs !== null) { last = r.h; } });
    return last >= 0 && last < rows.length - 1 ? " IFS values end at lead hour " + last + " (IFS runs that start at 06 and 18 UTC are shorter than the Zeus forecast)." : "";
  }
  function readoutText(r) {
    return '<span class="num">' + utc(r.t) + " (lead hour " + r.h + ")</span><br>Observed " + fmt(r.obs, 1) + ' °C, <span class="zeus">Zeus ' + fmt(r.zeus, 1) + "</span> °C, IFS " + fmt(r.ifs, 1) + " °C";
  }
  function setCursor(i) {
    var svg = document.querySelector("#hourly-chart svg"); if (!svg || !cur) { return; }
    i = Math.max(0, Math.min(cur.rows.length - 1, i)); cur.idx = i;
    var x = cur.c.X(i).toFixed(1), g = svg.querySelector(".cursor-layer");
    g.innerHTML = '<line class="cursor" x1="' + x + '" x2="' + x + '" y1="' + cur.c.m.t + '" y2="' + (cur.c.m.t + cur.c.ph) + '"/>';
    $("readout").innerHTML = readoutText(cur.rows[i]);
  }
  function bindHourly() {
    var svg = document.querySelector("#hourly-chart svg"); if (!svg) { return; }
    function at(ev) {
      var b = svg.getBoundingClientRect(), x = (ev.clientX - b.left) * (cur.c.W / b.width);
      return Math.round((x - cur.c.m.l) / cur.c.pw * (cur.c.x1 - cur.c.x0));
    }
    svg.addEventListener("pointermove", function (ev) { setCursor(at(ev)); });
    svg.addEventListener("pointerdown", function (ev) { setCursor(at(ev)); });
    svg.addEventListener("keydown", function (ev) {
      var step = ev.shiftKey ? 24 : 1, i = cur.idx === null ? 0 : cur.idx;
      if (ev.key === "ArrowRight") { setCursor(i + step); } else if (ev.key === "ArrowLeft") { setCursor(i - step); }
      else if (ev.key === "Home") { setCursor(0); } else if (ev.key === "End") { setCursor(cur.rows.length); } else { return; }
      ev.preventDefault();
    });
  }
  function hourlyTable(rows) {
    var h = '<div class="scroll" role="region" tabindex="0" aria-label="Hourly values every six hours, scrollable table"><table><caption>Every sixth hour of the run, degrees Celsius. Empty cells have no ERA5 value yet.</caption><thead><tr><th class="l" scope="col">Valid time (UTC)</th><th scope="col">Lead hour</th><th scope="col">Observed</th><th scope="col" class="zeus">Zeus</th><th scope="col">IFS</th></tr></thead><tbody>';
    rows.forEach(function (r) {
      if (r.h % 6) { return; }
      h += '<tr><th scope="row">' + r.t.replace("T", " ") + "</th><td>" + r.h + "</td><td>" + (r.obs === null ? "" : fmt(r.obs, 1)) + '</td><td class="zeus">' + fmt(r.zeus, 1) + "</td><td>" + fmt(r.ifs, 1) + "</td></tr>";
    });
    return h + "</tbody></table></div>";
  }

  function ledger(place) {
    var sc = D.scores[place], scored = {}, hc = D.summary.hash_check, src = {};
    sc.runs.forEach(function (r) { scored[r.run] = r.scored_hours; });
    D.runIds.forEach(function (id) { var k = D.runs[id].commitment.source; src[k] = (src[k] || 0) + 1; });
    var h = '<p class="ledger-sum">Across all ' + hc.runs + " runs: header hash equals the chain commitment for " + hc.header_matches_chain + " of " + hc.runs + " (" +
      Object.keys(src).map(function (k) { return (src[k] === hc.runs ? "all read" : src[k] + " read") + " from the " + k; }).join(", ") + "); published values reproduce the hash for " + hc.published_values_reproduce_hash + " of " + hc.runs + ".</p>";
    h += '<div class="scroll" role="region" tabindex="0" aria-label="Run ledger, scrollable table"><table class="stack"><caption>One row per Zeus run, newest first. Select a run to draw it above; miner hotkey and source are in the details below.</caption><thead><tr><th class="l" scope="col">Run start</th><th scope="col">Commitment block</th><th scope="col">Minutes after model start</th>' +
      '<th scope="col">Header hash equals chain</th><th scope="col">Published values reproduce hash</th><th scope="col">Scored hours here</th></tr></thead><tbody>';
    D.runIds.slice().reverse().forEach(function (id) {
      var r = D.runs[id], c = r.commitment, sel = id === S.run;
      h += '<tr' + (sel ? ' class="sel"' : "") + '><th scope="row" data-label="Run start"><button type="button" class="runbtn" data-run="' + id + '" aria-pressed="' + sel + '">' + runLabel(id) + "</button></th>" +
        '<td data-label="Commitment block">' + c.set_at_block + '</td><td data-label="Minutes after model start">' + fmt(c.minutes_after_model_start, 1) +
        '</td><td data-label="Header hash equals chain">' + (c.status === "header_matches_chain" ? "yes" : c.status === "mismatch" ? "no, differs" : "not read") +
        '</td><td data-label="Published values reproduce hash">' + (r.recomputed_equals_header ? "yes" : "no") + '</td><td data-label="Scored hours here">' + (scored[id] === undefined ? "0" : scored[id]) + "</td></tr>";
    });
    return h + "</tbody></table></div>";
  }
  function runDetail(run) {
    var r = D.runs[run], c = r.commitment;
    var rows = [
      ["Model start", utc(r.model_start_utc)], ["Miner hotkey", r.miner_hotkey, "hash"],
      ["Hash in the file header", r.header.prediction_hash, "hash"], ["Hash on chain", c.on_chain_hash, "hash"],
      ["Header hash equals chain hash", c.on_chain_hash === r.header.prediction_hash ? "yes, identical" : "no, they differ"],
      ["Commitment set at block", String(c.set_at_block) + " (chain time " + utc(c.block_time_utc) + ")"],
      ["Read at block", c.read_block + " from " + c.source],
      ["Hash recomputed from the published values", r.recomputed_hash + " (" + (r.recomputed_equals_header ? "equals" : "does not equal") + " the header hash)", "hash"],
      ["File", r.file.name]
    ];
    return "<dl class=\"kv\">" + rows.map(function (x) { return "<dt>" + esc(x[0]) + "</dt><dd" + (x[2] ? ' class="hash"' : "") + ">" + esc(x[1]) + "</dd>"; }).join("") + "</dl>";
  }

  function renderNow() {
    var lz = leadZero(S.place), d1 = D.scores[S.place].by_lead_day[0], nm = esc(placeLabel(D.byId[S.place]));
    $("now").innerHTML = "Now showing " + nm + (lz ? ": lead hour 0 error Zeus " + fmt(lz.zeus) + " / IFS " + fmt(lz.ifs) + " °C" : ":") + "; lead day 1 with each model's constant offset removed, Zeus " + fmt(d1.zeus_mae_debiased_c) + " / IFS " + fmt(d1.ifs_mae_debiased_c) + " °C. " +
      '<a href="#panel">Jump to the results for ' + esc(D.byId[S.place].name) + ".</a>";
  }
  function renderPanel() {
    var p = D.byId[S.place], sc = D.scores[S.place], lz = leadZero(S.place);
    var off = sc.offset_from_era5_early_c, panel = $("place-panel"), w = Math.floor(panel.clientWidth || 720);
    var lc = leadChart(S.place, lz, w);
    var html = '<h2 id="h-panel">' + esc(placeLabel(p)) + "</h2>" +
      '<p class="small">Latitude ' + fmt(p.latitude, 2) + ", longitude " + fmt(p.longitude, 2) + "; grid cell " + fmt(p.grid_latitude, 2) + ", " + fmt(p.grid_longitude, 2) + ". " +
      plural(D.runIds.length, "run", "runs") + " scored. Constant offset from ERA5 over lead hours 0 to 5: Zeus " + sgn(off.zeus) + " °C, IFS " + sgn(off.ifs) + " °C. The debiased columns remove these two numbers.</p>" +
      "<h3>Error by lead day</h3>" + (lz ? '<p>At lead hour 0, the first hour of each forecast, the error at this place is already ' + fmt(lz.zeus) + " °C for Zeus and " + fmt(lz.ifs) + " °C for IFS. Read the lead-day rows against that starting gap.</p>" : "") +
      leadTable(S.place, lz) +
      '<figure><div class="chart" id="lead-chart">' + lc.html + "</div>" + Charts.legend([{ cls: "zeus", text: "Zeus" }, { cls: "ifs", text: "ECMWF IFS" }]) + "<figcaption>" + esc(lc.label) + "</figcaption></figure>" +
      "<h3>The same runs for every lead day</h3>" + commonTable(S.place) +
      '<h3>Hourly values for one run</h3><div class="row-tools"><div><label for="run-sel">Run</label><select id="run-sel">' +
      D.runIds.slice().reverse().map(function (id) { return '<option value="' + id + '"' + (id === S.run ? " selected" : "") + ">" + runLabel(id) + "</option>"; }).join("") + "</select></div></div>" +
      '<div id="hourly-box"></div>' +
      "<h3>Run ledger</h3><p>Each run was written by one miner, who committed a hash of its own forecast bytes on chain after the model start. The ledger says when, and whether the hash printed in the published file is the one on chain. It does not say the published values are the committed ones: recompressing them gave the committed hash for " + D.summary.hash_check.published_values_reproduce_hash + " of " + D.summary.hash_check.runs + " runs.</p>" +
      '<div id="ledger-box">' + ledger(S.place) + '</div><div id="detail-box"></div>';
    panel.innerHTML = html; renderNow();
    var tr = $("toggle-rows");
    if (tr) { tr.addEventListener("click", function () { S.showAll = !S.showAll; renderPanel(); $("toggle-rows").focus(); }); }
    $("run-sel").addEventListener("change", function (e) { setRun(e.target.value, true); });
    $("ledger-box").addEventListener("click", function (e) { var b = e.target.closest("button[data-run]"); if (b) { setRun(b.getAttribute("data-run"), true); } });
    renderRun();
  }
  function renderRun() {
    var w = Math.floor($("place-panel").clientWidth || 720);
    var hr = renderHourly(S.place, S.run, w);
    $("hourly-box").innerHTML = '<figure><div class="chart" id="hourly-chart">' + hr.svg + "</div>" +
      Charts.legend([{ cls: "obs", text: "Observed (ERA5)" }, { cls: "zeus", text: "Zeus" }, { cls: "ifs", text: "ECMWF IFS" }]) +
      '<p class="readout" id="readout" aria-live="polite">Move over the chart, or focus it and use the arrow keys, to read one hour.</p><figcaption>' + esc(hr.summary) + "</figcaption></figure>" +
      '<details><summary>Values behind the chart</summary>' + hourlyTable(hr.rows) + "</details>";
    bindHourly();
    var rows = document.querySelectorAll("#ledger-box tbody tr");
    D.runIds.slice().reverse().forEach(function (id, i) {
      var on = id === S.run; rows[i].classList.toggle("sel", on);
      rows[i].querySelector("button").setAttribute("aria-pressed", on);
    });
    var sel = $("run-sel"); if (sel) { sel.value = S.run; }
    $("detail-box").innerHTML = "<details><summary>Hashes, blocks and file for " + runLabel(S.run) + "</summary>" + runDetail(S.run) + "</details>";
  }

  /* ---------- overview ---------- */
  function overviewRows() {
    return D.places.map(function (p) {
      var r = D.scores[p.id].by_lead_day.filter(function (d) { return d.lead_day === S.overDay; })[0], lz = leadZero(p.id);
      var g0 = lz ? lz.ifs - lz.zeus : null;
      return r ? { p: p, name: p.name, zeus: r.zeus_mae_c, ifs: r.ifs_mae_c, gap: r.ifs_mae_c - r.zeus_mae_c, gapDeb: r.ifs_mae_debiased_c - r.zeus_mae_debiased_c, gap0: g0, runs: r.runs } : { p: p, name: p.name, zeus: null, ifs: null, gap: null, gapDeb: null, gap0: g0, runs: 0 };
    });
  }
  function renderOverview() {
    var rows = overviewRows(), k = S.sortKey, dir = S.sortDir;
    rows.sort(function (a, b) {
      var x = a[k], y = b[k];
      if (x === null && y === null) { return 0; } if (x === null) { return 1; } if (y === null) { return -1; }
      return (typeof x === "string" ? x.localeCompare(y) : x - y) * dir;
    });
    function th(key, text, cls) {
      var s = S.sortKey === key ? (S.sortDir === 1 ? "ascending" : "descending") : "none";
      return '<th scope="col" aria-sort="' + s + '"' + (cls ? ' class="' + cls + '"' : "") + '><button type="button" data-sort="' + key + '">' + text + "</button></th>";
    }
    var h = '<div class="scroll" role="region" tabindex="0" aria-label="All places, scrollable table"><table><caption>Lead day ' + S.overDay + ". MAE in degrees Celsius. A gap is IFS error minus Zeus error. The debiased gap is the same with each model's constant offset removed. The lead-hour-0 gap is the same difference at the first hour of each forecast, before any forecasting has happened.</caption><thead><tr>" +
      th("name", "Place", "l") + th("gapDeb", "Debiased gap (°C)") + th("gap0", "Lead hour 0 gap (°C)") + th("gap", "Raw gap (°C)") + th("zeus", "Zeus MAE (°C)", "zeus") + th("ifs", "IFS MAE (°C)") + th("runs", "Runs", "runs") + "</tr></thead><tbody>";
    function gp(v) { return v === null ? "n/a" : sgn(v); }
    rows.forEach(function (r) {
      h += '<tr><th scope="row"><a href="?place=' + r.p.id + '" data-place="' + r.p.id + '">' + esc(r.p.name) + "</a> <small>" + esc(r.p.country) + "</small></th><td>" + gp(r.gapDeb) + "</td><td>" + gp(r.gap0) + "</td><td>" + gp(r.gap) + '</td><td class="zeus">' + fmt(r.zeus) + "</td><td>" + fmt(r.ifs) + '</td><td class="runs">' + r.runs + "</td></tr>";
    });
    $("over-table").innerHTML = h + "</tbody></table></div>";
  }
  function initOverview() {
    var days = D.summary.by_lead_day.filter(function (r) { return r.shown_by_default; });
    $("over-day").innerHTML = days.map(function (r) { return '<option value="' + r.lead_day + '">Day ' + r.lead_day + " (" + plural(r.runs, "run", "runs") + ")</option>"; }).join("");
    $("over-day").addEventListener("change", function (e) { S.overDay = +e.target.value; renderOverview(); });
    $("over-table").addEventListener("click", function (e) {
      var b = e.target.closest("button[data-sort]");
      if (b) {
        var key = b.getAttribute("data-sort");
        if (S.sortKey === key) { S.sortDir = -S.sortDir; } else { S.sortKey = key; S.sortDir = 1; }
        renderOverview();
        var nb = document.querySelector('#over-table button[data-sort="' + key + '"]'); if (nb) { nb.focus(); }
      }
    });
    renderOverview();
  }

  /* ---------- prose computed from the data ---------- */
  function renderLimits() {
    var s = D.summary, l0 = s.lead_hour_0, d1 = s.by_lead_day[0], hc = s.hash_check, cs = s.common_run_set.by_lead_day[0];
    var src = {}; D.runIds.forEach(function (id) { var k = D.runs[id].commitment.source; src[k] = (src[k] || 0) + 1; });
    var mins = D.runIds.map(function (id) { return D.runs[id].commitment.minutes_after_model_start; });
    var srcText = Object.keys(src).map(function (k) { return src[k] + " from the " + k; }).join(", ");
    var h = "<h3>What it shows</h3><ul>" +
      "<li>For each place, the mean absolute error of Zeus and of IFS against ERA5 by lead day, with the number of runs and hours behind every row.</li>" +
      "<li>The header hash of the published file equals the miner's on-chain commitment for " + hc.header_matches_chain + " of " + hc.runs + " runs (" + srcText + "). The commitments were set between " + fmt(Math.min.apply(null, mins), 1) + " and " + fmt(Math.max.apply(null, mins), 1) + " minutes after the model start.</li>" +
      "<li>Across all " + s.places + " places and " + s.runs.length + " runs, the lead-hour-0 error is " + fmt(l0.zeus_mae_c) + " °C for Zeus and " + fmt(l0.ifs_mae_c) + " °C for IFS, and the lead day 1 error is " + fmt(d1.zeus_mae_c) + " and " + fmt(d1.ifs_mae_c) + ". With each model's constant offset removed, lead day 1 is " + fmt(d1.zeus_mae_debiased_c) + " and " + fmt(d1.ifs_mae_debiased_c) + ". On the " + s.common_run_set.runs.length + " runs that reach lead day " + s.common_run_set.through_lead_day + ", lead day 1 is " + fmt(cs.zeus_mae_c) + " and " + fmt(cs.ifs_mae_c) + ".</li></ul>" +
      "<h3>What it does not show</h3><ul>" +
      "<li>A commitment shows when the miner fixed the hash of its own forecast bytes, about " + fmt(Math.min.apply(null, mins), 0) + " to " + fmt(Math.max.apply(null, mins), 0) + " minutes after the model start. It does not tie the values shown here to that hash (next point), and it is not a record made before the weather happened.</li>" +
      "<li>The published values could not be tied to the committed hash. The miner hashes its own compressed bytes, which are not published, and recompressing the published values reproduced " + hc.published_values_reproduce_hash + " of " + hc.runs + " hashes (per-run attempts are in <a href=\"data/runs.json\">runs.json</a>; a wider matrix of settings on one run is in <a href=\"data/hash-matrix/2026120406.json\">this file</a> and <a href=\"data/hash-matrix/2026120406-threads.json\">the thread-count file</a>). A header that equals the chain does not say the values are untouched.</li>" +
      "<li>Much of the raw gap between Zeus and IFS is already there at lead hour 0, where nothing has been forecast yet. IFS is read in its own grid cell and compared with ERA5, and Zeus is trained on ERA5, which favours Zeus when ERA5 is the truth. Compare the lead-hour-0 row with the lead-day rows and use the debiased and same-runs numbers.</li>" +
      "<li>ERA5 is a reanalysis, not a station measurement, and a grid cell is about 25 km wide. Only 2 m temperature is scored. Few runs and few days stand behind each place, so differences of a few tenths of a degree are within the spread of weather.</li>" +
      "<li>Zeus values in the published files are stored at reduced precision (steps of 0.125 to 0.25 K), which adds up to about 0.125 K to each hourly error.</li>" +
      "<li>The Zeus team publishes its own benchmarks. This page is an independent, per-place view from open data.</li></ul>";
    $("limits-body").innerHTML = h;
  }
  function renderWitness() {
    var sn = D.snaps, first = sn[0], last = sn[sn.length - 1];
    var ent = sn.map(function (x) { return x.entries; }), cc = {};
    sn.forEach(function (x) { var k = x.crosscheck || "key set only (older format)"; cc[k] = (cc[k] || 0) + 1; });
    var firstDue = new Date(Date.parse(first.time.slice(0, 16) + "Z") + 7 * 86400000).toISOString().slice(0, 10);
    var used = D.runIds.filter(function (id) { return D.runs[id].commitment.source.indexOf("SN19") === 0; }).length;
    var h = "<p>Miners on subnet 18 commit a hash of their prediction for each run, and the chain keeps only the latest commitment per miner. The public RPC of subnet 19 serves state for roughly the last 100 blocks, so an older commitment cannot be read back through it. A scheduled job therefore records the commitments as they stand and keeps them in the repository.</p>" +
      "<p>" + plural(sn.length, "snapshot", "snapshots") + " so far, blocks " + first.block + " to " + last.block + ", chain time " + utc(first.time) + " to " + utc(last.time) + ", " + Math.min.apply(null, ent) + " to " + Math.max.apply(null, ent) + " commitments in each. Cross-check against the archive node: " +
      Object.keys(cc).map(function (k) { return cc[k] + " " + k; }).join(", ") + ". " + (used === 0 ? "None of the " + D.runIds.length + " scored runs uses a snapshot yet: all were read from the archive node, because the snapshots started after those runs. The first run a snapshot covers should be published around " + firstDue + " (expected, not yet done)." : plural(used, "scored run uses a snapshot", "scored runs use a snapshot") + " as its source; the others were read from the archive node, because the snapshots started after those runs.") + "</p>" +
      "<p>Each snapshot holds the block number and hash, the chain time, and for every commitment the storage key, the account, the raw value and the decoded fields. A snapshot is not backfilled: the job samples when it runs, which is not every hour, and a commitment cycle that falls between samples is lost because the endpoint no longer has the state; runs from such cycles fall back to the archive node. The witness shows what the chain held at the sampled blocks. It does not show forecast quality, and a commitment set and overwritten between two samples is not seen.</p>";
    h += '<div class="scroll" role="region" tabindex="0" aria-label="Commitment snapshots, scrollable table"><table><caption>Snapshots in the repository, newest first.</caption><thead><tr><th class="l" scope="col">Chain time</th><th scope="col">Cross-check</th><th scope="col">Block</th><th scope="col">Commitments</th><th scope="col">File</th></tr></thead><tbody>';
    sn.slice().reverse().forEach(function (x) {
      h += '<tr><th scope="row">' + utc(x.time) + "</th><td>" + esc(x.crosscheck || "key set only") + "</td><td>" + x.block + "</td><td>" + x.entries + '</td><td><a href="data/commitments/' + esc(x.file) + '">' + esc(x.file) + "</a></td></tr>";
    });
    $("witness-body").innerHTML = h + "</tbody></table></div>";
  }

  /* ---------- state and routing ---------- */
  function setRun(run, push) {
    if (!D.runs[run]) { run = defaultRun(); }
    S.run = run; renderRun(); if (push) { writeUrl(true); }
  }
  function writeUrl(replace) {
    var q = "?place=" + S.place + (S.run !== defaultRun() ? "&run=" + S.run : "");
    history[replace ? "replaceState" : "pushState"](null, "", q);
  }
  function setPlace(id, opts) {
    opts = opts || {};
    if (!D.byId[id]) { id = DEFAULT_PLACE; }
    S.place = id; renderGroups(); renderMap(); renderPanel();
    document.title = placeLabel(D.byId[id]) + " | Hindsight: SN18 Zeus forecasts against observed weather";
    if (opts.url !== false) { writeUrl(opts.replace); }
    if (opts.focus) { var h = $("h-panel"); h.setAttribute("tabindex", "-1"); h.focus(); h.scrollIntoView({ block: "start" }); }
  }
  function fromUrl() {
    var q = new URLSearchParams(location.search), pl = q.get("place"), run = q.get("run");
    S.run = run && D.runs[run] ? run : defaultRun();
    var known = pl && D.byId[pl];
    setPlace(known ? pl : DEFAULT_PLACE, { url: false });
    if (pl && !known) {
      $("status").insertAdjacentHTML("beforeend", " The place \"" + esc(pl) + "\" is not one of the presets, so " + esc(D.byId[DEFAULT_PLACE].name) + " is shown.");
    }
  }

  function bind() {
    function pick(e) {
      var a = e.target.closest("[data-place]");
      if (!a || e.ctrlKey || e.metaKey || e.shiftKey) { return; }
      e.preventDefault();
      setPlace(a.getAttribute("data-place"), { focus: true });
    }
    $("place-groups").addEventListener("click", pick);
    $("map").addEventListener("click", pick);
    $("over-table").addEventListener("click", pick);
    $("q").addEventListener("input", function (e) { S.query = e.target.value.trim(); renderGroups(); });
    $("q").addEventListener("keydown", function (e) {
      if (e.key === "Enter") {
        var hit = D.places.filter(function (p) { return matches(p, S.query); })[0];
        if (hit) { setPlace(hit.id, { focus: true }); }
      }
    });
    window.addEventListener("popstate", fromUrl);
    var t = null, lastW = $("place-panel").clientWidth;
    window.addEventListener("resize", function () {
      clearTimeout(t);
      t = setTimeout(function () {
        var w = $("place-panel").clientWidth;
        if (w !== lastW) { lastW = w; renderMap(); var pos = window.scrollY; renderPanel(); window.scrollTo(0, pos); }
      }, 150);
    });
  }

  load().then(function () {
    renderStatus(); renderLimits(); renderWitness(); initOverview(); bind(); fromUrl();
  }).catch(function (err) {
    $("status").innerHTML = '<span class="err">Could not load the data files: ' + esc(err.message) + ". Serve the repository root over HTTP, for example with python -m http.server.</span>";
  });
})();
