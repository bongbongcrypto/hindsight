/* Hindsight page. Aggregates come from data/overview.json (built by pipeline/overview.py); the rest is computed here from the JSON files in data/. */
(function () {
  "use strict";
  var esc = Charts.esc;
  var REGIONS = ["Africa", "Asia", "Europe", "North America", "South America", "Oceania", "Antarctica"];
  var DEFAULT_PLACE = "london";
  var SETS = ["recent", "seasonal"];
  var SETNAME = { recent: "Recent set", seasonal: "Seasonal set" };
  var MAXDAY = 15;
  var VAR = {
    constant: { z: "zeus_mae_debiased_c", i: "ifs_mae_debiased_c", g: "gap_debiased_c", inc: "gap_debiased_includes_zero", name: "a constant offset" },
    diurnal: { z: "zeus_mae_debiased_diurnal_c", i: "ifs_mae_debiased_diurnal_c", g: "gap_debiased_diurnal_c", inc: "gap_debiased_diurnal_includes_zero", name: "an offset that depends on the hour of day" }
  };
  var D = { sets: {}, obsIdx: {}, points: {}, observed: {}, ov: null, smoothReady: false }; // loaded data
  var Q = {}; // requests in flight or done, by path
  var S = { place: null, run: null, sample: "recent", showAll: false, sortKey: "name", sortDir: 1, overDay: 1, query: "" };
  var $ = function (id) { return document.getElementById(id); };

  function fmt(n, d) { if (n === null || n === undefined || !isFinite(n)) { return "n/a"; }
    d = d === undefined ? 2 : d; var k = Math.pow(10, d);
    return (Math.round((Math.abs(n) + 1e-9) * k) / k * (n < 0 ? -1 : 1)).toFixed(d); }
  function sgn(n, d) { if (n === null || n === undefined || !isFinite(n)) { return "n/a"; }
    var t = fmt(Math.abs(n), d); return (n > 0 && +t !== 0 ? "+" : n < 0 && +t !== 0 ? "−" : "") + t; }
  function num(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ","); }
  function utc(s) { return s.slice(0, 16).replace("T", " ") + " UTC"; }
  function runLabel(r) { return r.slice(0, 4) + "-" + r.slice(4, 6) + "-" + r.slice(6, 8) + " " + r.slice(8, 10) + ":00 UTC"; }
  function runDate(r) { return r.slice(0, 4) + "-" + r.slice(4, 6) + "-" + r.slice(6, 8); }
  function plural(n, one, many) { return n + " " + (n === 1 ? one : many); }
  /* sorted day numbers as words: three or more in a row become "a to b" */
  function dayList(ds) {
    var items = [], i = 0;
    while (i < ds.length) {
      var j = i;
      while (j + 1 < ds.length && ds[j + 1] === ds[j] + 1) { j++; }
      if (j - i >= 2) { items.push(ds[i] + " to " + ds[j]); } else { for (var x = i; x <= j; x++) { items.push(String(ds[x])); } }
      i = j + 1;
    }
    return items.length === 1 ? items[0] : items.slice(0, -1).join(", ") + " and " + items[items.length - 1];
  }
  function getJSON(path) {
    if (!Q[path]) {
      Q[path] = fetch(path, { cache: "no-cache" }).then(function (r) { if (!r.ok) { throw new Error(path + " " + r.status); } return r.json(); });
      Q[path].catch(function () { delete Q[path]; });
    }
    return Q[path];
  }
  function getText(path) {
    return fetch(path, { cache: "no-cache" }).then(function (r) { if (!r.ok) { throw new Error(path + " " + r.status); } return r.text(); });
  }
  function pair(z, i) { return '<span class="zeus">' + fmt(z) + "</span> / " + fmt(i); }
  function ciText(ci) { return ci ? "[" + sgn(ci[0]) + ", " + sgn(ci[1]) + "]" : "n/a"; }
  function ciPlain(ci) { return ci ? "[" + fmt(ci[0]) + ", " + fmt(ci[1]) + "]" : "n/a"; }
  function active() { return S.sample === "all" ? SETS : [S.sample]; }
  function setOf(run) { return D.runs[run].set === "seasonal" ? "seasonal" : "recent"; }
  function setRange(k) { var ids = D.sets[k].runIds; return runDate(ids[0]) + " to " + runDate(ids[ids.length - 1]); }
  function setRangeH(k) { var ids = D.sets[k].runIds; return nw(runDate(ids[0])) + " to " + nw(runDate(ids[ids.length - 1])); }
  function setTitle(k) { return SETNAME[k] + ", " + plural(D.sets[k].runIds.length, "run", "runs"); }
  function activeRunIds() { var out = []; active().forEach(function (k) { out = out.concat(D.sets[k].runIds); }); return out; }

  /* result class of a gap (IFS error minus Zeus error): zeus, ifs, unclear (interval includes 0) or null (no value) */
  function classify(gap, ci, includes) {
    if (gap === null || gap === undefined || !isFinite(gap)) { return null; }
    if (!ci || includes) { return "unclear"; }
    return gap > 0 ? "zeus" : "ifs";
  }
  function rowStats(row, k) {
    if (!row) { return null; }
    var v = VAR[D.sets[k].variant], z = row[v.z], f = row[v.i], c = row.ci90 || null;
    var gap = z === null || z === undefined || f === null || f === undefined ? null : f - z;
    var ci = c ? c[v.g] : null, inc = c ? c[v.inc] : null;
    return { z: z, i: f, gap: gap, ci: ci, cls: classify(gap, ci, inc), rawGap: row.ifs_mae_c - row.zeus_mae_c, rawCi: c ? c.gap_c : null, row: row };
  }
  function dayRow(k, place, day) {
    var rows = D.sets[k].scores[place].by_lead_day;
    for (var j = 0; j < rows.length; j++) { if (rows[j].lead_day === day) { return rows[j]; } }
    return null;
  }
  /* aggregated numbers come from data/overview.json; the per-place score files are read only for the chosen place */
  function ovDay(k, place, day) {
    var pl = D.ov.sets[k].places[place], r = pl && pl.days[String(day)];
    if (!r) { return null; }
    return { z: r.deb_zeus, i: r.deb_ifs, gap: r.deb_gap, ci: r.deb_ci, cls: r.class, rawGap: r.raw_gap, rawCi: r.raw_ci, rawZ: r.zeus_mae, rawI: r.ifs_mae, row: { hours: r.hours, runs: r.runs } };
  }
  function placeResult(k, place) { return ovDay(k, place, 1); }
  /* one status per place for the map and the text list */
  function placeStatus(place) { return D.ov.map_status[place][S.sample] || "unclear"; }
  function heroSet() { return S.sample === "seasonal" ? "seasonal" : "recent"; }
  function mapSets() { return S.sample === "all" ? SETS : [S.sample]; }
  var STATUS_TEXT = { zeus: "Zeus closer", ifs: "IFS closer", unclear: "undecided", differ: "sets differ" };

  /* ---------- loading ---------- */
  function load() {
    return Promise.all([
      getJSON("data/places.json"), getJSON("data/summary.json"), getJSON("data/summary-seasonal.json"), getJSON("data/runs.json"),
      getText("data/commitments/index.jsonl"), getJSON("data/overview.json")
    ]).then(function (r) {
      D.places = r[0].places; D.runs = r[3].runs; D.ov = r[5];
      [r[1], r[2]].forEach(function (sm) {
        var k = sm.set === "seasonal" ? "seasonal" : "recent";
        D.sets[k] = { key: k, summary: sm, runIds: sm.runs.slice(), scores: {} };
        var d1 = sm.by_lead_day[0];
        D.sets[k].variant = d1[VAR.diurnal.z] !== null && d1[VAR.diurnal.z] !== undefined ? "diurnal" : "constant";
      });
      D.snaps = r[4].split("\n").filter(Boolean).map(function (l) { return JSON.parse(l); });
      D.byId = {}; D.places.forEach(function (p) { D.byId[p.id] = p; });
    });
  }
  /* the score files and the observed series of one place, both sets */
  function ensurePlace(id) {
    var jobs = [];
    SETS.forEach(function (k) {
      var dir = k === "seasonal" ? "data/scores-seasonal/" : "data/scores/";
      if (!D.sets[k].scores[id]) { jobs.push(getJSON(dir + id + ".json").then(function (j) { D.sets[k].scores[id] = j; })); }
    });
    jobs.push(ensureObserved(id));
    return Promise.all(jobs);
  }
  function ensureObserved(id) {
    if (D.observed[id]) { return Promise.resolve(); }
    return getJSON("data/observed/" + id + ".json").then(function (j) {
      var ix = {}; j.times_utc.forEach(function (t, i) { ix[t] = i; }); D.obsIdx[id] = ix; D.observed[id] = j;
    });
  }
  function ensureRun(id) {
    if (D.points[id]) { return Promise.resolve(); }
    return getJSON("data/points/" + id + ".json").then(function (j) { D.points[id] = j; });
  }
  function placeLoaded(id) { return !!(D.observed[id] && D.sets.recent.scores[id] && D.sets.seasonal.scores[id] && D.points[S.run]); }

  /* ---------- derived numbers ---------- */
  function eraEnd() {
    var best = "";
    Object.keys(D.runs).forEach(function (id) { var t = D.runs[id].scoring.last_observed_hour_utc; if (t > best) { best = t; } });
    return best;
  }
  function obsAt(place, t16) {
    var i = D.obsIdx[place][t16];
    return i === undefined ? null : D.observed[place].temperature_2m[i];
  }
  /* lead hour 0 for a place and a set: raw error at the model start hour over every run with an observation (data/overview.json) */
  function leadZero(place, k) {
    var l = D.ov.sets[k].places[place].lead_hour_0;
    return l ? { runs: l.runs, hours: l.runs, zeus: l.zeus_mae, ifs: l.ifs_mae, zeusCloser: l.zeus_closer_share } : null;
  }
  /* mean over the common run set of a set, by lead day, with the main debiased variant of that set */
  function commonSet(place, k) {
    var s = D.sets[k], cs = s.summary.common_run_set, v = VAR[s.variant], set = {};
    cs.runs.forEach(function (r) { set[r] = true; });
    var by = {};
    D.sets[k].scores[place].runs.forEach(function (r) {
      if (!set[r.run]) { return; }
      r.lead_days.forEach(function (d) {
        var b = by[d.lead_day] || (by[d.lead_day] = { hours: 0, z: 0, i: 0, dh: 0, zd: 0, id: 0 });
        b.hours += d.hours; b.z += d.hours * d.zeus_mae_c; b.i += d.hours * d.ifs_mae_c;
        if (d[v.z] !== null && d[v.z] !== undefined && d[v.i] !== null && d[v.i] !== undefined) { b.dh += d.hours; b.zd += d.hours * d[v.z]; b.id += d.hours * d[v.i]; }
      });
    });
    var out = [];
    for (var j = 1; j <= Math.min(MAXDAY, cs.through_lead_day); j++) {
      var b = by[j];
      if (b && b.hours) { out.push({ day: j, hours: b.hours, zeus: b.z / b.hours, ifs: b.i / b.hours, zeusDeb: b.dh ? b.zd / b.dh : null, ifsDeb: b.dh ? b.id / b.dh : null }); }
    }
    return out;
  }
  /* reproduction of the committed hash from the published values, from runs.json */
  function hashFacts(ids) {
    var rep = [], not = [], chain = 0, src = {};
    ids.forEach(function (id) {
      var r = D.runs[id];
      (r.recomputed_equals_header ? rep : not).push(id);
      if (r.commitment.status === "header_matches_chain") { chain++; }
      src[r.commitment.source] = (src[r.commitment.source] || 0) + 1;
    });
    rep.sort(); not.sort();
    return { n: ids.length, rep: rep, not: not, chain: chain, src: src };
  }
  function snapshotRuns() {
    var ids = Object.keys(D.runs), n = 0;
    ids.forEach(function (id) { if (D.runs[id].commitment.source.indexOf("SN19") === 0) { n++; } });
    return { used: n, total: ids.length };
  }

  /* ---------- masthead ---------- */
  function nw(t) { return '<span class="nw">' + t + "</span>"; }
  function growthFacts(k) {
    var cs = D.sets[k].summary.common_run_set, g = cs && cs.gap_growth ? cs.gap_growth : [];
    if (!g.length) { return null; }
    var first = g.slice(0, 6).map(function (r) { return r.gap_c; }), last = g[g.length - 1];
    return { runs: cs.runs.length, days: g.length, lo: Math.min.apply(null, first), hi: Math.max.apply(null, first), nfirst: first.length, last: last };
  }
  function growthText(k) {
    var f = growthFacts(k);
    if (!f) { return ""; }
    var l = f.last, t = "On the " + f.runs + " runs that reach lead day " + l.lead_day + ", the raw gap is between " + sgn(f.lo) + " and " + sgn(f.hi) + " on days 1 to " + f.nfirst + " and " + sgn(l.gap_c) + " on day " + l.lead_day + ". ";
    t += l.growth_includes_zero ? "That is not clearly different from the gap at lead hour 0 on the same runs (" + sgn(l.gap_lead_hour_0_c) + "; difference " + sgn(l.growth_c) + " " + ciText(l.growth_ci90) + ")."
      : "That is " + sgn(l.growth_c) + " " + ciText(l.growth_ci90) + " above the gap at lead hour 0 on the same runs (" + sgn(l.gap_lead_hour_0_c) + "), and only this difference is growth with lead time.";
    return t;
  }
  function commitLine() {
    var parts = active().map(function (k) {
      var f = hashFacts(D.sets[k].runIds);
      return f.rep.length + " of " + f.n + " " + k + " runs";
    });
    var all = hashFacts(activeRunIds()), mn = Infinity, mx = -Infinity;
    activeRunIds().forEach(function (id) { var m = D.runs[id].commitment.minutes_after_model_start; mn = Math.min(mn, m); mx = Math.max(mx, m); });
    return "Commitments: the header hash equals the chain commitment for " + all.chain + " of " + all.n + " runs, set " + fmt(mn, 0) + " to " + fmt(mx, 0) + " minutes after the model start. Recompressing the published values reproduces that hash for " + parts.join(" and ") + ". A header equal to the chain does not show the values are untouched.";
  }
  function verdictSet(k) {
    var s = D.sets[k], r = s.summary.by_lead_day[0], st = rowStats(r, k), v = VAR[s.variant], c = r.ci90, n = D.places.length;
    var cnt = D.ov.sets[k].verdict.day1_counts;
    var l0 = s.summary.lead_hour_0, l0raw = l0.ifs_mae_c - l0.zeus_mae_c, diurnal = s.variant === "diurnal";
    var gap = diurnal ? st.gap : st.rawGap, ci = diurnal ? st.ci : st.rawCi;
    var cls = diurnal ? st.cls : classify(gap, ci, c ? c.gap_includes_zero : null);
    var zv = diurnal ? st.z : r.zeus_mae_c, iv = diurnal ? st.i : r.ifs_mae_c;
    var lead = cls === "zeus" ? "Zeus is closer to ERA5 than IFS by " + fmt(gap) + " \u00b0C" : cls === "ifs" ? "IFS is closer to ERA5 than Zeus by " + fmt(-gap) + " \u00b0C" : "Zeus and IFS are undecided (gap " + sgn(gap) + " \u00b0C)";
    var h = "<p><strong>" + esc(SETNAME[k]) + "</strong>, " + plural(s.runIds.length, "run", "runs") + ", " + nw(runDate(s.runIds[0])) + " to " + nw(runDate(s.runIds[s.runIds.length - 1])) + ". At lead day 1, " + lead + ", 90% interval " + ciText(ci) + ".</p>";
    var sub = [];
    if (diurnal) {
      var l0d = l0[v.i] - l0[v.z];
      sub.push('<span class="zeus">Zeus ' + fmt(zv) + "</span>, IFS " + fmt(iv) + " \u00b0C after removing an offset that depends on the hour of day (fitted on other runs). Raw gap " + sgn(st.rawGap) + " " + ciText(st.rawCi) + ".");
      sub.push("At lead hour 0 the same gap is " + sgn(l0d) + " " + ciText(l0.ci90[v.g]) + ": the lead at day 1 is " + (l0d >= st.gap ? "no larger than" : "larger than") + " the lead at the model start hour.");
    } else {
      var cg = st.gap;
      sub.push('<span class="zeus">Zeus ' + fmt(zv) + "</span>, IFS " + fmt(iv) + " \u00b0C, raw. A constant offset fitted on valid hours 00 to 05 UTC " + (Math.abs(cg - st.rawGap) < 0.03 ? "leaves the gap at " : "changes the gap to ") + sgn(cg) + " " + ciText(st.ci) + "; it cannot remove IFS's offset that depends on the hour of day.");
      sub.push("At lead hour 0 the raw gap is " + sgn(l0raw) + " " + ciText(l0.ci90.gap_c) + ", " + (l0raw >= st.rawGap ? "no smaller than" : "smaller than") + " the gap at lead day 1.");
      var gt = growthText(k); if (gt) { sub.push(gt); }
    }
    sub.push("At lead day 1 Zeus is closer at " + cnt.zeus + " of " + n + " places, IFS at " + cnt.ifs + ", undecided at " + cnt.unclear + (diurnal ? ". With 90% intervals, about " + Math.round(n * 0.1) + " of " + n + " places would exclude 0 by chance even with no true difference." : ". Most of that repeats the gap at the start hour."));
    var bits = ["no offset removed " + sgn(st.rawGap) + " " + ciText(st.rawCi)];
    if (diurnal) { bits.push("a constant offset " + sgn(r.ifs_mae_debiased_c - r.zeus_mae_debiased_c) + " " + ciText(c.gap_debiased_c)); }
    var gf = diurnal ? growthText(k) : "";
    return { main: h + '<p class="vsub">' + sub.join(" ") + "</p>", sub: "<li><strong>" + esc(SETNAME[k]) + ":</strong> gap with " + bits.join("; ") + ". Raw gap at lead hour 0: " + sgn(l0raw) + " " + ciText(l0.ci90.gap_c) + "." + (gf ? " " + esc(gf) : "") + "</li>" };
  }
  function renderVerdict() {
    var parts = active().map(verdictSet);
    var h = parts.map(function (x) { return x.main; }).join("");
    h += '<p class="vsub vcommit">' + esc(commitLine()) + "</p>";
    h += '<p class="vnote">Gap = IFS error minus Zeus error. ERA5 is the truth here and Zeus is trained on ERA5, which favours Zeus.</p>';
    h += '<details class="vdet"><summary>Gap under other offset choices, and at lead hour 0</summary><ul>' + parts.map(function (x) { return x.sub; }).join("") + '</ul><p class="small">The intervals resample whole runs as if independent, but runs six hours apart share weather, so they are narrower than they should be.</p></details>';
    $("verdict").innerHTML = h;
  }
  /* the first screen: one sentence, three figures, in plain words; numbers from data/overview.json */
  /* the reproduced_only block of a summary: day 1 and lead hour 0 on the runs whose published values the Zeus recipe reproduces */
  function reproducedSentence(k) {
    var ro = D.sets[k].summary.reproduced_only, MIN = D.sets[k].summary.min_runs_shown_by_default || 3;
    if (!ro) { return ""; }
    var sp = (S.sample === "all" ? " " : "");
    if (ro.runs_reproduced === 0) { return sp + "The Zeus team\u2019s hash recipe reproduces none of these " + ro.runs_checked + " runs, so these figures cannot be limited to reproduced runs."; }
    if (ro.runs_reproduced < MIN || !ro.day1 || !ro.lead_hour_0) { return sp + "The Zeus team\u2019s hash recipe reproduces " + ro.runs_reproduced + " of these " + ro.runs_checked + " runs, too few for figures of their own."; }
    function part(r) {
      var dd = r.ci90 && r.ci90.gap_debiased_diurnal_c && r.ifs_mae_debiased_diurnal_c !== null && r.ifs_mae_debiased_diurnal_c !== undefined;
      var z = dd ? r.zeus_mae_debiased_diurnal_c : r.zeus_mae_debiased_c, f = dd ? r.ifs_mae_debiased_diurnal_c : r.ifs_mae_debiased_c;
      return { dd: dd, text: sgn(f - z) + " " + ciText(dd ? r.ci90.gap_debiased_diurnal_c : r.ci90.gap_debiased_c) + " with the same offset removed and " + sgn(r.ifs_mae_c - r.zeus_mae_c) + " " + ciText(r.ci90.gap_c) + " raw" };
    }
    var a = part(ro.day1), b = part(ro.lead_hour_0);
    var what = a.dd ? "with an offset that depends on the hour of day removed" : "with a constant offset removed";
    /* a proper subset is not a random draw: which runs reproduce cannot be separated from date and miner key (data/README, hash check) */
    var tied = ro.runs_reproduced < ro.runs_checked ? " Which runs reproduce goes together with their dates and miner keys here, so this is not a test of the hash alone." : "";
    return sp + "On the " + ro.runs_reproduced + " of " + ro.runs_checked + " runs whose hash the Zeus team\u2019s recipe reproduces, with offsets estimated from those runs alone: day 1 gap " + a.text.replace("with the same offset removed", what) + "; at lead hour 0 " + b.text + "." + tied;
  }
  function renderHero() {
    var k = heroSet(), v = D.ov.sets[k].verdict, d1 = v.day1, l0 = v.lead_hour_0, hl = v.headline, ids = D.sets[k].runIds;
    /* both sets: day 1 and lead hour 0 compared on the same offset-removed measure */
    var diurnal = v.variant === "diurnal", hasDeb = d1.deb_gap !== null && d1.deb_gap !== undefined;
    var gap = hasDeb ? d1.deb_gap : hl.gap, cls = hasDeb && d1.deb_class ? d1.deb_class : hl.class;
    var U = "\u00a0\u00b0C";
    var lead = cls === "zeus" ? "Zeus was closer to ERA5, the reanalysis used as the observed weather, than ECMWF IFS by " + fmt(gap) + U
      : cls === "ifs" ? "ECMWF IFS was closer to ERA5, the reanalysis used as the observed weather, than Zeus by " + fmt(-gap) + U
      : "Zeus and ECMWF IFS could not be told apart against ERA5, the reanalysis used as the observed weather (gap " + sgn(gap) + U + ", the 90% interval includes 0)";
    var basis;
    if (hasDeb) {
      var l0d = l0.deb_gap, cmp = "";
      if (l0d !== null && l0d !== undefined) {
        if (cls !== "zeus" || l0d <= 0) { cmp = ", against " + sgn(l0d) + U + " at the model start hour (lead hour 0)"; }
        else if (Math.abs(gap - l0d) <= 0.01) { cmp = ", about the same as at the model start hour (lead hour 0)"; }
        else if (gap < l0d) { cmp = ", no larger than the " + sgn(l0d) + U + " it already has at the model start hour (lead hour 0)"; }
        else { cmp = ", more than the " + sgn(l0d) + U + " at the model start hour (lead hour 0)"; }
      }
      basis = (diurnal ? " once each model\u2019s offset that depends on the hour of day is removed" : " once each model\u2019s constant offset is removed") + cmp;
    } else {
      basis = " on raw errors" + (cls === "zeus" && l0.raw_gap >= d1.raw_gap ? ", no more than the " + sgn(l0.raw_gap) + U + " gap already present at lead hour 0" : "");
    }
    $("hero-full").innerHTML = "<p>At lead day 1, over " + v.places + " places and the " + SETNAME[k].toLowerCase() + " (" + plural(ids.length, "run", "runs") + ", " + nw(runDate(ids[0])) + " to " + nw(runDate(ids[ids.length - 1])) + "), " + esc(lead) + basis + ".</p>";
    var off = diurnal ? "offset removed" : "constant offset removed";
    var figs = hasDeb ? [
      ["Day 1, " + off, d1.deb_gap, d1.deb_ci],
      ["Lead hour 0, " + off, l0.deb_gap, l0.deb_ci],
      ["Day 1, raw gap", d1.raw_gap, d1.raw_ci]
    ] : [
      ["Day 1, raw gap", d1.raw_gap, d1.raw_ci],
      ["Lead hour 0, raw gap", l0.raw_gap, l0.raw_ci],
      ["Day 1, " + off, d1.deb_gap, d1.deb_ci]
    ];
    $("hero-figs").innerHTML = figs.map(function (f) {
      return '<li><span class="fl">' + esc(f[0]) + '</span><span class="fv">' + sgn(f[1]) + ' <small>\u00b0C</small></span><span class="fs"><span class="nw">' + ciText(f[2]) + "</span></span></li>";
    }).join("");
    var share = l0.raw_gap > 0 && l0.deb_gap !== null && l0.deb_gap !== undefined ? (l0.raw_gap - l0.deb_gap) / l0.raw_gap : null;
    $("figs-raw0").textContent = !hasDeb || share === null ? "" : "Raw gap at lead hour 0: " + sgn(l0.raw_gap) + U + ", of which " + sgn(l0.raw_gap - l0.deb_gap) + U + " goes when each model\u2019s offset is removed.";
    /* sensitivity check: whole start dates resampled instead of runs (no field when one run per date) */
    var sd = D.sets[k].summary, sdKey = diurnal ? "gap_debiased_diurnal_c" : "gap_debiased_c";
    var sd1 = sd.by_lead_day[0] && sd.by_lead_day[0].ci90 && sd.by_lead_day[0].ci90.by_start_date, sd0 = sd.lead_hour_0 && sd.lead_hour_0.ci90 && sd.lead_hour_0.ci90.by_start_date;
    $("figs-sd").textContent = "";
    if (hasDeb && sd1 && sd0 && sd1[sdKey] && sd0[sdKey]) {
      $("figs-sd").textContent = " Resampling start dates instead of runs: " + ciText(sd1[sdKey]) + " at day 1.";
      $("figs-raw0").textContent += (share === null ? "" : " ") + "Resampling whole start dates instead of runs gives " + ciText(sd1[sdKey]) + " at day 1 and " + ciText(sd0[sdKey]) + " at lead hour 0 with the same offset removed. This is a sensitivity check over " + sd1.dates + " start dates; with few dates it is itself rough.";
    }
    var other = k === "seasonal" ? "recent" : "seasonal", ov = D.ov.sets[other].verdict, oids = D.sets[other].runIds;
    var ovar = ov.variant === "diurnal" ? "an offset that depends on the hour of day" : "a constant offset";
    $("hero-set2").textContent = !oids.length ? "" : SETNAME[other] + ", all " + D.places.length + " places" + (other === "seasonal" ? " (" + oids.length + " weekly 00 UTC runs, " : " (" + plural(oids.length, "run", "runs") + ", ") + runDate(oids[0]) + " to " + runDate(oids[oids.length - 1]) + "): day 1 gap " + sgn(ov.day1.deb_gap) + " " + ciText(ov.day1.deb_ci) + " with " + ovar + " removed" + (ov.lead_hour_0 && ov.lead_hour_0.deb_gap !== null && ov.lead_hour_0.deb_gap !== undefined ? ", " + sgn(ov.lead_hour_0.deb_gap) + " at lead hour 0 with the same offset removed" : "") + ".";
    $("hero-note").textContent = reproducedSentence(k).trim();
    $("hero-verdict").innerHTML = '<p class="vline">' + esc(verdictLine(v)) + "</p>";
    $("hero-scope").textContent = scopeLine(k, v);
    hashLine(); sn19Line();
    /* masthead: scoring date, newest run start, and where the observed (ERA5) hours end */
    var last = Object.keys(D.runs).concat(ids, oids).sort().pop(), gen = [D.sets.recent.summary.generated_at_utc, D.sets.seasonal.summary.generated_at_utc].filter(Boolean).sort().pop(), era = eraEnd();
    var tail = (last ? "newest run started " + runDate(last) : "") + (last && era ? " \u00b7 " : "") + (era ? "ERA5 to " + utc(era) : "");
    $("mast-scored").innerHTML = (gen ? "Scored " + esc(gen.slice(0, 10)) : "") + (tail ? '<span class="mast-data">' + (gen ? " \u00b7 " : "") + esc(tail) + "</span>" : "");
  }
  /* the one-line result of the first screen. v is D.ov.sets[k].verdict. Rules: the day 1 figure is offset removed when the file has it, and is
     always followed by lead hour 0 on the same measure; "already" only when the lead hour 0 interval excludes 0 on the same side; no raw gap alone;
     "the runs do not show which model is closer" when the day 1 interval includes 0, never a phrase that implies a tie */
  function verdictLine(v) {
    var d1 = v.day1, l0 = v.lead_hour_0 || {}, hl = v.headline || {}, U = "\u00a0\u00b0C", P = v.places;
    var hasDeb = d1.deb_gap !== null && d1.deb_gap !== undefined;
    var g1 = hasDeb ? d1.deb_gap : hl.gap, cls = hasDeb && d1.deb_class ? d1.deb_class : hl.class;
    var g0 = hasDeb ? l0.deb_gap : l0.raw_gap, ci0 = hasDeb ? l0.deb_ci : l0.raw_ci;
    var basis = !hasDeb ? "with no offset removed" : v.variant === "diurnal" ? "with each model\u2019s offset removed" : "with each model\u2019s constant offset removed";
    var head = "Over " + P + " places at day 1, " + (cls === "zeus" ? "Zeus is " + fmt(g1) + U + " closer to ERA5 than IFS " : cls === "ifs" ? "IFS is " + fmt(-g1) + U + " closer to ERA5 than Zeus " : "the runs do not show which model is closer to ERA5 ") + basis;
    if (g0 === null || g0 === undefined || !isFinite(g0)) {
      var raw0 = hasDeb ? l0.raw_gap : null;
      return head + (raw0 === null || raw0 === undefined ? "; this file has no lead hour 0 value." : "; at the model start hour the gap with no offset removed was " + sgn(raw0) + U + ".");
    }
    var r1 = +fmt(g1), r0 = +fmt(g0), side0 = r0 > 0 ? "zeus" : r0 < 0 ? "ifs" : null, sure0 = !!ci0 && side0 !== null && (ci0[0] > 0 || ci0[1] < 0);
    var name = { zeus: "Zeus", ifs: "IFS" };
    if (!ci0) { return head + "; at the model start hour the gap is " + sgn(g0) + U + " (no interval)."; }
    if (!sure0) { return head + "; at the model start hour the gap is " + sgn(g0) + U + " (interval includes 0)."; }
    if (cls === side0) {
      if (Math.abs(r1) < Math.abs(r0)) { return head + "; at the model start hour " + name[side0] + " was already " + fmt(Math.abs(g0)) + U + " closer."; }
      if (Math.abs(r1) === Math.abs(r0)) { return head + ", the same as at the model start hour."; }
      return head + ", more than the " + fmt(Math.abs(g0)) + U + " at the model start hour.";
    }
    return head + "; at the model start hour " + name[side0] + " was " + fmt(Math.abs(g0)) + U + " closer.";
  }
  /* what the numbers cover: set, runs, dates, places, and what ERA5 is */
  function scopeLine(k, v) {
    var ids = D.sets[k].runIds, both = S.sample === "all" ? " Both is selected; this block shows the recent set." : "";
    return SETNAME[k] + ": " + plural(ids.length, "run", "runs") + ", " + plural(v.places, "place", "places") + ", " + runDate(ids[0]) + " to " + runDate(ids[ids.length - 1]) +
      ". ERA5, the observed weather, is a reanalysis Zeus is trained on." + both;
  }
  /* hash result on the first screen, with the two groups named: scored runs (the two sets) and spot checks (outside both sets) */
  function hashLine() {
    var c = reproChecks(), rs = c.rs, bs = rs.by_set || {}, recent = bs.recent || { checked: 0, reproduced: 0 }, seasonal = bs.seasonal || { checked: 0, reproduced: 0 }, spot = bs.check_only || { checked: 0, reproduced: 0 };
    var scoredN = recent.checked + seasonal.checked, scoredRep = recent.reproduced + seasonal.reproduced;
    var sc = c.rows.filter(function (r) { return r.set === "recent" || r.set === "seasonal"; });
    var read = sc.filter(function (r) { return r.header_equals_chain !== null && r.header_equals_chain !== undefined; }).length, eq = sc.filter(function (r) { return r.header_equals_chain === true; }).length;
    var allChain = !!read && eq === read && read === scoredN;
    var chain = !read ? "" : allChain ? "printed hash = on-chain commitment for all " + scoredN + " scored runs"
      : "printed hash = on-chain commitment for " + eq + " of " + plural(read, "scored run", "scored runs") + " read against the chain";
    var recentTxt = recent.checked > 0 && recent.reproduced === 0 ? " (none of the " + recent.checked + " recent)" : recent.checked > 0 && recent.reproduced === recent.checked ? " (all " + recent.checked + " recent)" : "";
    var recipe = scoredN ? "the Zeus team\u2019s recipe rebuilds it for " + scoredRep + (allChain ? " of them" : " of " + scoredN + " scored runs") + recentTxt + (spot.checked ? " and " + spot.reproduced + " of " + plural(spot.checked, "spot check", "spot checks") : "") : "";
    var first = [chain, recipe].filter(Boolean).join("; ");
    if (!first) { $("hero-hash").textContent = ""; return; }
    $("hero-hash").innerHTML = "Hash check: " + esc(first) + ". <a href=\"#check\">Which runs reproduce</a> goes together with dates and miner keys; cause not established.";
  }
  /* subnet 19 line: reads the ledger fields read_via_snapshot, snapshot_eligible and archive_crosscheck when overview.json has them, else today's wording */
  function sn19Line() {
    var L = D.ov.ledger || {}, total = 0, read = 0, elig = 0, has = true, cc = { match: 0, differs: 0, unavailable: 0 }, haveCc = true, seen = 0;
    SETS.forEach(function (k) {
      var x = L[k];
      if (!x) { return; }
      seen++; total += x.runs || 0;
      if (typeof x.read_via_snapshot !== "number" || typeof x.snapshot_eligible !== "number") { has = false; return; }
      read += x.read_via_snapshot; elig += x.snapshot_eligible;
      if (x.archive_crosscheck && typeof x.archive_crosscheck.match === "number") { cc.match += x.archive_crosscheck.match; cc.differs += x.archive_crosscheck.differs || 0; cc.unavailable += x.archive_crosscheck.unavailable || 0; } else { haveCc = false; }
    });
    var link = '<a href="#witness">subnet 19 witness snapshot</a>', t;
    if (has && seen && total > 0) {
      elig = Math.max(elig, read);
      if (read > 0) {
        t = "Commitments: " + read + " of " + plural(total, "scored run", "scored runs") + (read === 1 ? " was" : " were") + " read through a " + link + (elig > read ? " (" + elig + " are covered by one)" : "") + ", the rest from the archive node" +
          (haveCc ? "; cross-checked against the archive node: " + cc.match + " match, " + cc.differs + " differ, " + cc.unavailable + " unavailable" : "") + ".";
      } else if (elig > 0) {
        t = "Commitments: " + elig + " of " + plural(total, "scored run is", "scored runs are") + " covered by a " + link + ", but none was read through one yet; all " + total + " were read from the archive node.";
      } else {
        t = "Commitments: none of the " + plural(total, "scored run is", "scored runs are") + " covered by a " + link + " yet; all were read from the archive node.";
      }
    } else {
      var sn = snapshotRuns();
      t = sn.used === 0
        ? "Commitments: all " + sn.total + " scored runs were read from the archive node, none through a " + link + " yet."
        : "Commitments: " + sn.used + " of " + sn.total + " scored runs " + (sn.used === 1 ? "was" : "were") + " read through a " + link + ", " + (sn.total - sn.used) + " from the archive node.";
    }
    $("hero-sn19").innerHTML = t;
  }
  function renderPlaceSelect() {
    $("place-select").innerHTML = REGIONS.map(function (rg) {
      var list = D.places.filter(function (p) { return p.continent === rg; });
      return list.length ? '<optgroup label="' + esc(rg) + '">' + list.map(function (p) { return '<option value="' + p.id + '">' + esc(placeLabel(p)) + "</option>"; }).join("") + "</optgroup>" : "";
    }).join("");
    $("place-select").value = S.place;
  }
  /* lead-day rows of a place from data/overview.json, in the shape leadChart reads */
  function ovRows(place, k) {
    var days = D.ov.sets[k].places[place].days, out = [];
    Object.keys(days).map(Number).sort(function (x, y) { return x - y; }).forEach(function (d) {
      if (d <= MAXDAY) { var r = days[String(d)]; out.push({ lead_day: d, zeus_mae_c: r.zeus_mae, ifs_mae_c: r.ifs_mae, runs: r.runs, hours: r.hours, raw_gap: r.raw_gap, deb_gap: r.deb_gap, deb_ci: r.deb_ci, cls: r.class }); }
    });
    return out;
  }
  function placeLine(place, k) {
    var p = D.byId[place], d1 = ovDay(k, place, 1), lz = leadZero(place, k), name = VAR[D.ov.sets[k].variant].name, U = "\u00a0\u00b0C";
    if (!d1) { return placeLabel(p) + ": no lead-day-1 row in this set."; }
    var verdict = d1.cls === "zeus" ? "Zeus closer by " + fmt(d1.gap) + U : d1.cls === "ifs" ? "IFS closer by " + fmt(-d1.gap) + U : "undecided (gap " + sgn(d1.gap) + U + ")";
    return p.name + ", day 1: " + verdict + " with " + name + " removed from each model " + ciText(d1.ci) + "; raw gap " + sgn(d1.rawGap) + U + (lz ? "; lead hour 0, raw " + sgn(lz.ifs - lz.zeus) + U : "") + ".";
  }
  /* the hero chart reads only data/overview.json, so it draws before the place files arrive */
  function renderHeroChart() {
    var k = heroSet(), p = D.byId[S.place], box = $("hero-chart"), rows = ovRows(S.place, k);
    var w = Math.floor(box.clientWidth || 600), lz = leadZero(S.place, k), lc = leadChart(S.place, k, lz, w, w < 520 ? 220 : 270, rows);
    box.innerHTML = lc.html;
    $("hero-legend").innerHTML = Charts.legend([{ cls: "zeus", text: "Zeus" }, { cls: "ifs", text: "ECMWF IFS" }]);
    $("hero-cap").textContent = placeLabel(p) + ", " + setTitle(k) + ". Mean absolute error against ERA5 in \u00b0C, lower is closer; lead hour 0 is drawn apart.";
    $("hero-place").textContent = placeLine(S.place, k);
    var h = '<div class="scroll" role="region" tabindex="0" aria-label="Values behind the chart, scrollable table"><table><caption>' + esc(placeLabel(p)) + ", " + esc(setTitle(k)) + ". Mean absolute error in degrees Celsius. Gap = IFS minus Zeus. Offset removed: " + esc(VAR[D.ov.sets[k].variant].name) + " of each model, estimated from the other runs; at lead hour 0 it is computed only for all places together (given at the top), not per place.</caption><thead><tr><th class=\"l\" scope=\"col\">Lead</th><th scope=\"col\" class=\"zeus\">Zeus MAE (\u00b0C)</th><th scope=\"col\">IFS MAE (\u00b0C)</th><th scope=\"col\">Raw gap (\u00b0C)</th><th scope=\"col\">Offset-removed gap (\u00b0C)<span class=\"sub\">90% interval</span></th></tr></thead><tbody>";
    if (lz) { h += '<tr class="h0"><th scope="row">Lead hour 0</th><td class="zeus">' + fmt(lz.zeus) + "</td><td>" + fmt(lz.ifs) + "</td><td>" + sgn(lz.ifs - lz.zeus) + '</td><td class="muted">n/a</td></tr>'; }
    rows.forEach(function (r) { h += '<tr><th scope="row">Day ' + r.lead_day + (r.hours < 24 * r.runs || r.runs < D.sets[k].runIds.length ? " <small>(partial)</small>" : "") + '<small class="sub">' + plural(r.runs, "run", "runs") + ", " + num(r.hours) + ' h</small></th><td class="zeus">' + fmt(r.zeus_mae_c) + "</td><td>" + fmt(r.ifs_mae_c) + "</td><td>" + sgn(r.raw_gap) + "</td><td>" + sgn(r.deb_gap) + '<small class="sub">' + ciText(r.deb_ci) + "</small></td></tr>"; });
    $("hero-table").innerHTML = h + "</tbody></table></div>";
  }
  function renderSampler() {
    var all = D.sets.recent.runIds.length + D.sets.seasonal.runIds.length;
    var labels = { all: "Both (" + all + ")", recent: "Recent (" + D.sets.recent.runIds.length + ")", seasonal: "Seasonal (" + D.sets.seasonal.runIds.length + ")" };
    Array.prototype.forEach.call(document.querySelectorAll(".sampler button"), function (b) {
      var key = b.getAttribute("data-sample"); b.textContent = labels[key]; b.setAttribute("aria-pressed", key === S.sample ? "true" : "false");
    });
    var d = { recent: "the newest runs, four a day, " + setRangeH("recent"), seasonal: "the 00 UTC run of every seventh day, " + setRangeH("seasonal") + ", reaching lead day 15" };
    $("sample-note").innerHTML = "Recent set: " + d.recent + ". Seasonal set: " + d.seasonal + ". Each set has its own offsets and intervals. The Both sets view shows them one after the other and never pools them.";
  }
  function renderStatus() {
    var sn = snapshotRuns(), due = firstDue();
    var commit = sn.used === 0
      ? "Commitments: all " + sn.total + " scored runs were read from the archive node; none was read through a subnet 19 snapshot yet (the first run a snapshot covers is expected from about " + due + ")."
      : "Commitments: " + sn.used + " of " + sn.total + " scored runs " + (sn.used === 1 ? "was" : "were") + " read through a subnet 19 snapshot, " + (sn.total - sn.used) + " from the archive node.";
    $("status").textContent = plural(sn.total, "run", "runs") + " scored in two sets on " + utc(D.sets.recent.summary.generated_at_utc) + ". ERA5 observations in the files end " + utc(eraEnd()) + ". " + commit + " Data are published about a week after each run.";
    $("place-count").textContent = D.places.length + " preset places";
  }
  function firstDue() {
    var f = D.snaps[0];
    return new Date(Date.parse(f.time.slice(0, 16) + "Z") + 7 * 86400000).toISOString().slice(0, 10);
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
  function dotShape(cls, x, y) {
    if (cls === "ifs") { return '<rect class="dot i" x="' + (x - 3.5).toFixed(1) + '" y="' + (y - 3.5).toFixed(1) + '" width="7" height="7" transform="rotate(45 ' + x + " " + y + ')"/>'; }
    if (cls === "differ") { return '<rect class="dot x" x="' + (x - 3.5).toFixed(1) + '" y="' + (y - 3.5).toFixed(1) + '" width="7" height="7"/>'; }
    return '<circle class="dot ' + (cls === "zeus" ? "z" : "u") + '" cx="' + x + '" cy="' + y + '" r="3.8"/>';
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
      var x = +X(p.longitude).toFixed(1), y = +Y(p.latitude).toFixed(1), cur = p.id === S.place, st = placeStatus(p.id);
      g += '<a href="?place=' + p.id + '" data-place="' + p.id + '" tabindex="-1" aria-label="' + esc(placeLabel(p) + ": " + STATUS_TEXT[st]) + '"' + (cur ? ' aria-current="true"' : "") + '><title>' + esc(placeLabel(p) + ": " + STATUS_TEXT[st]) +
        '</title><circle class="hit" cx="' + x + '" cy="' + y + '" r="13"/>' + (cur ? '<circle class="ring" cx="' + x + '" cy="' + y + '" r="8"/>' : "") + dotShape(st, x, y) + "</a>";
      if (cur) {
        var right = x < W - 90;
        sel = '<text class="lbl" x="' + (right ? x + 11 : x - 11) + '" y="' + (y + 4) + '" text-anchor="' + (right ? "start" : "end") + '">' + esc(p.name) + "</text>";
      }
    });
    el.innerHTML = '<svg class="map" viewBox="0 0 ' + W + " " + H + '" width="' + W + '" height="' + H + '" role="group" aria-label="Map of the preset places, each dot coloured by the lead day 1 result">' + g + sel + "</svg>";
  }
  function renderMapLegend() {
    var sw = function (inner) { return '<svg class="chart" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">' + inner + "</svg>"; };
    var multi = S.sample === "all";
    var groups = { zeus: [], ifs: [], unclear: [], differ: [] };
    D.places.forEach(function (p) { groups[placeStatus(p.id)].push(p.name); });
    var nP = D.places.length, cnt = function (g) { return " (" + g.length + " of " + nP + " places)"; };
    var items = [
      [sw('<circle class="dot z" cx="6" cy="6" r="4"/>'), "Zeus closer: 90% interval above 0" + (multi ? " in both sets" : "") + cnt(groups.zeus)],
      [sw('<rect class="dot i" x="2.5" y="2.5" width="7" height="7" transform="rotate(45 6 6)"/>'), "IFS closer: 90% interval below 0" + (multi ? " in both sets" : "") + cnt(groups.ifs)],
      [sw('<circle class="dot u" cx="6" cy="6" r="4"/>'), "undecided: 90% interval includes 0" + (multi ? " in both sets" : "") + cnt(groups.unclear)]
    ];
    if (multi) { items.push([sw('<rect class="dot x" x="2.5" y="2.5" width="7" height="7"/>'), "sets differ: the two sets give different results" + cnt(groups.differ)]); }
    $("map-legend").innerHTML = items.map(function (it) { return "<li>" + it[0] + "<span>" + esc(it[1]) + "</span></li>"; }).join("");
    var k0 = mapSets()[0], wideBy = {}, wideIds = {}, riseZ = {}, riseI = {};
    mapSets().forEach(function (k) {
      wideBy[k] = 0; riseZ[k] = 0; riseI[k] = 0;
      D.places.forEach(function (p) {
        var q = placeResult(k, p.id);
        if (q && q.gap !== null && q.gap - q.rawGap > 0.05) { wideBy[k]++; wideIds[p.id] = 1; }
        if (q && q.z !== null && q.z !== undefined && q.rawZ !== null && q.rawZ !== undefined && q.z - q.rawZ > 0.05) { riseZ[k]++; }
        if (q && q.i !== null && q.i !== undefined && q.rawI !== null && q.rawI !== undefined && q.i - q.rawI > 0.05) { riseI[k]++; }
      });
    });
    var wide = Object.keys(wideIds).length;
    var perSet = function (o) { return mapSets().map(function (k) { return plural(o[k], "place", "places") + (multi ? " in the " + SETNAME[k].toLowerCase() : ""); }).join(" and "); };
    var runsTxt = multi ? "the same runs within each set" : "the same " + plural(D.sets[k0].runIds.length, "run", "runs");
    $("map-note").textContent = "These are counts of places, not wins: every place is scored on " + runsTxt + ", and with 90% intervals about " + Math.round(nP * 0.1) + " of " + nP + " places would exclude 0 by chance even with no true difference. " +
      "Dot shape and colour: the lead day 1 gap after removing each model's offset out of sample (" + (multi ? "the recent set uses an hour-of-day offset, the seasonal set a constant" : VAR[D.sets[k0].variant].name) + "), IFS error minus Zeus error. Accent circle: Zeus closer. Grey diamond: IFS closer. Hollow circle: undecided." + (multi ? " Hollow square: the sets differ." : "") +
      (wide ? " At " + plural(wide, "place", "places") + (multi ? " (" + mapSets().map(function (k) { return wideBy[k] + " in the " + SETNAME[k].toLowerCase(); }).join(", ") + ")" : "") + " removing the offset moves the gap more than 0.05 °C towards Zeus compared with the raw gap; the place tables show both." : "") +
      " Removing the offset raises Zeus’s lead day 1 error by more than 0.05 °C at " + perSet(riseZ) + " (IFS’s error: " + perSet(riseI) + "); the cause is not established, and the place tables show both errors.";
    $("map-text-body").innerHTML = ["zeus", "ifs", "unclear", "differ"].filter(function (c) { return c !== "differ" || multi; }).map(function (c) {
      return "<p><strong>" + esc(STATUS_TEXT[c]) + " (" + groups[c].length + " of " + nP + " places)</strong>: " + (groups[c].length ? esc(groups[c].join(", ")) : "none") + ".</p>";
    }).join("");
  }

  /* ---------- place panel ---------- */
  function rowsFor(place, k) {
    var rows = D.sets[k].scores[place].by_lead_day, min = D.sets[k].summary.min_runs_shown_by_default || 3;
    return rows.filter(function (r) { return r.lead_day <= MAXDAY && (S.showAll || r.runs >= min); });
  }
  function hiddenCount(place, k) {
    var min = D.sets[k].summary.min_runs_shown_by_default || 3;
    return D.sets[k].scores[place].by_lead_day.filter(function (r) { return r.lead_day <= MAXDAY && r.runs < min; }).length;
  }
  function gapCell(st) {
    if (!st || st.gap === null) { return "n/a"; }
    return sgn(st.gap) + '<small class="sub">' + (st.ci ? ciText(st.ci) : "no interval, under 3 runs") + (st.cls === "unclear" && st.ci ? "<br>includes 0" : "") + "</small>";
  }
  function closerCell(share, hours) {
    return Math.round(share * 100) + '%<small class="sub">of ' + num(hours) + " h</small>";
  }
  function placeVerdict(place, k) {
    var st = placeResult(k, place), s = D.sets[k], v = VAR[s.variant];
    if (!st) { return ""; }
    var r = st.row, p = D.byId[place];
    var verdict = st.cls === "zeus" ? "Zeus is closer, and the interval excludes 0." : st.cls === "ifs" ? "IFS is closer, and the interval excludes 0." : st.ci ? "Undecided: the interval includes 0, so these runs do not show which model is closer here." : "There are too few runs for an interval.";
    if (st.gap !== null && st.gap - st.rawGap > 0.05) { verdict += " Removing the offset moves the gap towards Zeus; the raw gap here is " + sgn(st.rawGap) + " " + ciText(st.rawCi) + "."; }
    else if (st.gap !== null && st.gap - st.rawGap < -0.05) { verdict += " Removing the offset moves the gap towards IFS; the raw gap here is " + sgn(st.rawGap) + " " + ciText(st.rawCi) + "."; }
    if (st.z !== null && st.z !== undefined && st.rawZ !== null && st.rawZ !== undefined && st.z - st.rawZ > 0.05) { verdict += " Removing the offset raises Zeus\u2019s error here, from " + fmt(st.rawZ) + " to " + fmt(st.z) + " \u00b0C; the offset is fitted on other runs and the cause is not established."; }
    return "<p class=\"verdict-line\"><strong>" + esc(SETNAME[k]) + ", " + plural(s.runIds.length, "run", "runs") + ".</strong> " + esc(p.name) + " at lead day 1 (" + num(r.hours) + " h), with " + v.name + " removed from each model out of sample: " +
      '<span class="zeus">Zeus ' + fmt(st.z) + "</span> °C, IFS " + fmt(st.i) + " °C, gap " + sgn(st.gap) + " " + ciText(st.ci) + " °C (IFS minus Zeus). " + verdict + "</p>";
  }
  /* lead days where removing the fitted offset raises a model's error above its raw error: described, not explained */
  function offsetRise(zd, id) {
    var bits = [];
    if (zd.length) { bits.push("Zeus\u2019s error on lead " + (zd.length === 1 ? "day " : "days ") + dayList(zd)); }
    if (id.length) { bits.push("IFS\u2019s error on lead " + (id.length === 1 ? "day " : "days ") + dayList(id)); }
    if (!bits.length) { return ""; }
    return " Removing the offset raises " + bits.join(" and ") + " by more than 0.05\u00a0\u00b0C above the raw error; the offset is fitted on lead hours 0 to 5 of the other runs and the cause of the rise is not established, so read the raw MAE column there as well.";
  }
  function leadTable(place, k, lz) {
    var s = D.sets[k], v = VAR[s.variant], rows = rowsFor(place, k), hidden = hiddenCount(place, k);
    var h = '<div class="scroll" role="region" tabindex="0" aria-label="Error by lead day, ' + esc(SETNAME[k]) + ', scrollable table"><table class="pairs"><caption>' + esc(setTitle(k)) + ". Mean absolute error against ERA5 in degrees Celsius, Zeus and IFS side by side. Debiased: " + v.name + " of each model removed, estimated from the other runs of the set. The gap is IFS minus Zeus, with its 90% interval.</caption><thead><tr>" +
      '<th class="l" scope="col">Lead</th><th scope="col">Debiased gap (°C)<span class="sub">90% interval</span></th><th scope="col">Debiased MAE (°C)<span class="sub"><span class="zeus">Zeus</span> / IFS</span></th>' +
      '<th scope="col">MAE (°C)<span class="sub"><span class="zeus">Zeus</span> / IFS</span></th><th scope="col">Zeus closer<span class="sub">share of hours</span></th></tr></thead><tbody>';
    if (lz) {
      h += '<tr class="h0"><th scope="row">Lead hour 0<small class="sub">' + plural(lz.runs, "run", "runs") + "</small></th><td class=\"muted\">n/a</td><td class=\"muted\">n/a</td><td>" + pair(lz.zeus, lz.ifs) + "</td><td>" + closerCell(lz.zeusCloser, lz.hours) + "</td></tr>";
    }
    var nRuns = (s.scores[place].runs || []).length || s.runIds.length, worse = [], worseZ = [];
    rows.forEach(function (r) {
      var st = rowStats(r, k), ln = r.complete_days && r.runs >= nRuns ? "" : " <small>(partial)</small>";
      if (st && st.i !== null && st.i !== undefined && st.i - r.ifs_mae_c > 0.05) { worse.push(r.lead_day); }
      if (st && st.z !== null && st.z !== undefined && st.z - r.zeus_mae_c > 0.05) { worseZ.push(r.lead_day); }
      h += '<tr><th scope="row">Day ' + r.lead_day + ln + '<small class="sub">' + plural(r.runs, "run", "runs") + ", " + num(r.hours) + " h</small></th><td>" + gapCell(st) + "</td><td>" + (st.z === null ? "n/a" : pair(st.z, st.i)) + "</td><td>" + pair(r.zeus_mae_c, r.ifs_mae_c) + "</td><td>" + closerCell(r.zeus_closer_share, r.hours) + "</td></tr>";
    });
    h += "</tbody></table></div>";
    h += '<p class="table-note">"Partial" means some hours of that lead day have no ERA5 value yet; a run with no ERA5 hour in that lead day is left out of the row’s run count.' +
      offsetRise(worseZ, worse) + ' Lead hour 0 is one hour per run, so its percentage rests on only ' + (lz ? lz.hours : 0) + " hours and has no out-of-sample offset or interval at place level (the all-place lead-hour-0 numbers are at the top). Each row pools the runs that reach it, so rows rest on different runs and different weather; the next table uses the same runs for every day. Lead days with at least " + (s.summary.min_runs_shown_by_default || 3) + " runs are listed" + (function () { var mn = s.summary.min_runs_shown_by_default || 3, ok = rows.filter(function (r) { return r.runs >= mn; }); return ok.length ? " (here up to lead day " + ok[ok.length - 1].lead_day + ")" : ""; })() +
      (s.scores[place].by_lead_day.some(function (r) { return r.lead_day > MAXDAY; }) ? "; lead day " + (MAXDAY + 1) + " holds only each run’s last hour (lead hour " + (24 * MAXDAY) + ") and is not listed" : "") + ".</p>";
    if (hidden || S.showAll) {
      h += '<p><button type="button" data-toggle-rows="' + k + '">' + (S.showAll ? "Hide" : "Show") + " lead days with fewer than " + (s.summary.min_runs_shown_by_default || 3) + " runs</button></p>";
    }
    return h;
  }
  function leadChart(place, k, lz, width, height, given) {
    var rows = given || rowsFor(place, k), z = [], f = [], z0 = [], f0 = [], ticks = [], many = rows.length > 8, counts = rows.length <= 10;
    if (lz) { z0.push([0, lz.zeus]); f0.push([0, lz.ifs]); ticks.push({ v: 0, l1: "h0", l2: many ? "" : plural(lz.runs, "run", "runs") }); }
    rows.forEach(function (r) {
      z.push([r.lead_day, r.zeus_mae_c]); f.push([r.lead_day, r.ifs_mae_c]);
      if (!many || r.lead_day % 2 === 1) { ticks.push({ v: r.lead_day, l1: many ? "d" + r.lead_day : "day " + r.lead_day, l2: !counts ? "" : plural(r.runs, "run", "runs") }); }
    });
    var last = rows.length ? rows[rows.length - 1].lead_day : 1;
    var parts = rows.map(function (r) { return "Day " + r.lead_day + ": Zeus " + fmt(r.zeus_mae_c) + ", IFS " + fmt(r.ifs_mae_c); });
    var label = esc(SETNAME[k]) + ", " + plural(D.sets[k].runIds.length, "run", "runs") + ". Mean absolute error in degrees Celsius by lead. " + (lz ? "Lead hour 0: Zeus " + fmt(lz.zeus) + ", IFS " + fmt(lz.ifs) + ". " : "") + parts.join("; ") + ". Lead hour 0 is a single hour and is drawn apart from the lead-day line.";
    var c = Charts.lineChart({ width: width, height: height || 260, twoLine: counts, xDomain: [-0.4, last + 0.4], yZero: true, xTicks: ticks,
      series: [{ cls: "ifs", pts: f, markers: counts }, { cls: "zeus", pts: z, markers: counts }, { cls: "ifs", pts: f0, markers: true, noline: true }, { cls: "zeus", pts: z0, markers: true, noline: true }], yUnit: "°C", label: label });
    return { html: c.svg, label: label };
  }
  function commonTable(place, k) {
    var s = D.sets[k], v = VAR[s.variant], rows = commonSet(place, k), cs = s.summary.common_run_set, nr = cs.runs.length;
    var h = '<div class="scroll" role="region" tabindex="0" aria-label="Same runs for every lead day, ' + esc(SETNAME[k]) + ', scrollable table"><table class="pairs"><caption>' + esc(SETNAME[k]) + ": the same " + nr + " runs for every lead day (" + runLabel(cs.runs[0]) + " to " + runLabel(cs.runs[nr - 1]) + "). MAE in degrees Celsius, Zeus and IFS side by side; debiased with " + v.name + ", out of sample. No interval at place level for this table.</caption>" +
      '<thead><tr><th class="l" scope="col">Lead</th><th scope="col">MAE (°C)<span class="sub"><span class="zeus">Zeus</span> / IFS</span></th><th scope="col">Debiased MAE (°C)<span class="sub"><span class="zeus">Zeus</span> / IFS</span></th></tr></thead><tbody>';
    rows.forEach(function (r) {
      h += '<tr><th scope="row">Day ' + r.day + (r.hours < 24 * nr ? " <small>(partial)</small>" : "") + '<small class="sub">' + plural(nr, "run", "runs") + ", " + num(r.hours) + " h</small></th><td>" + pair(r.zeus, r.ifs) + "</td><td>" + (r.zeusDeb === null ? "n/a" : pair(r.zeusDeb, r.ifsDeb)) + "</td></tr>";
    });
    return h + "</tbody></table></div>";
  }

  /* hourly series for the chosen run */
  function hourly(place, run) {
    var pt = D.points[run], start = Date.parse(pt.model_start_utc), o = D.observed[place], idx = D.obsIdx[place];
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
  function scoreNote(rows, lastObs) {
    var total = rows.length, days = Math.ceil(total / 24);
    if (lastObs < 0) { return "None of the " + total + " hours of this run has an ERA5 value yet, so none is scored."; }
    if (lastObs >= total - 1) { return "This run forecasts " + total + " hours (about " + Math.floor(total / 24) + " days) and every hour already has an ERA5 value, so the whole run is scored."; }
    return "This run forecasts " + total + " hours (lead hours 0 to " + (total - 1) + ", about " + Math.floor(total / 24) + " days" + (total % 24 === 1 ? "; lead day " + days + " holds only the last hour" : "") + "). Only the shaded window, lead hours 0 to " + lastObs + " (to " + utc(rows[lastObs].t) + "), is scored, because an hour is scored only when ERA5 has it and ERA5 reaches Open-Meteo about 5 to 6 days late. The rest of the forecast is drawn for reference and is scored as ERA5 arrives, when the scoring job is run again.";
  }
  function renderHourly(place, run, width) {
    var hr = hourly(place, run), st = hourlyStats(hr.rows), rows = hr.rows;
    var series = function (key) { return rows.map(function (r) { return [r.h, r[key]]; }); };
    var ticks = [];
    for (var h = 0; h < rows.length; h += 48) {
      var t = rows[h].t;
      ticks.push({ v: h, l1: t.slice(5, 10), l2: t.slice(11, 16) });
    }
    var full = hr.lastObs >= rows.length - 1, last = rows.length - 1;
    var marks = hr.lastObs >= 0 && !full ? [{ x: hr.lastObs }] : [];
    var bands = hr.lastObs < 0 ? [{ x0: 0, x1: last, cls: "unscored", label: "not scored: no ERA5 yet" }] : full ? [{ x0: 0, x1: last, cls: "scored", label: "scored: ERA5 for every hour" }] :
      [{ x0: 0, x1: hr.lastObs, cls: "scored", label: "scored" }, { x0: hr.lastObs, x1: last, cls: "unscored", label: "not scored yet: no ERA5" }];
    var label = "Hourly 2 m temperature in degrees Celsius for the run starting " + runLabel(run) + " at " + placeLabel(D.byId[place]) + ": observed, Zeus and IFS. " +
      (st.n ? "Over " + st.n + " hours with all three values, mean absolute error is " + fmt(st.zeus) + " for Zeus and " + fmt(st.ifs) + " for IFS. " : "No hour has all three values. ") +
      (hr.lastObs < 0 ? "No ERA5 values yet." : full ? "ERA5 covers every hour of this run." : "ERA5 values end at " + utc(rows[hr.lastObs].t) + ".") + ifsEnd(rows);
    var c = Charts.lineChart({ width: width, height: 300, twoLine: true, yUnit: "°C", xDomain: [0, last], xTicks: ticks, marks: marks, bands: bands,
      series: [{ cls: "ifs", pts: series("ifs") }, { cls: "zeus", pts: series("zeus") }, { cls: "obs", pts: series("obs") }],
      label: label, attrs: ' tabindex="0" aria-describedby="readout"' });
    cur = { c: c, rows: rows, idx: null };
    return { svg: c.svg, summary: label, rows: rows, note: scoreNote(rows, hr.lastObs) };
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

  function ledgerSummary() {
    return active().map(function (k) {
      var f = hashFacts(D.sets[k].runIds), src = Object.keys(f.src).map(function (x) { return (f.src[x] === f.n ? "all read" : f.src[x] + " read") + " from the " + x; }).join(", ");
      var rep = f.rep.length + " of " + f.n, not = "";
      return "<p class=\"ledger-sum\"><strong>" + esc(SETNAME[k]) + ".</strong> Header hash equals the chain commitment for " + f.chain + " of " + f.n + " runs (" + esc(src) + "). Recompressing the published values gives the committed hash for " + rep + not + ".</p>";
    }).join("");
  }
  function ledger(place) {
    var scored = {};
    active().forEach(function (k) { D.sets[k].scores[place].runs.forEach(function (r) { scored[r.run] = r.scored_hours; }); });
    var h = '<div class="scroll" role="region" tabindex="0" aria-label="Run ledger, scrollable table"><table class="stack"><caption>' + plural(activeRunIds().length, "run", "runs") + ', newest first within each set. Select a run to draw it above; miner hotkey and source are in the details below.</caption><thead><tr><th class="l" scope="col">Run start</th><th scope="col">Set</th><th scope="col">Commitment block</th><th scope="col">Minutes after model start</th>' +
      '<th scope="col">Header hash equals chain</th><th scope="col">Published values reproduce hash</th><th scope="col">Scored hours here</th></tr></thead><tbody>';
    active().forEach(function (k) {
      D.sets[k].runIds.slice().reverse().forEach(function (id) {
        var r = D.runs[id], c = r.commitment, sel = id === S.run;
        h += '<tr' + (sel ? ' class="sel"' : "") + '><th scope="row" data-label="Run start"><button type="button" class="runbtn" data-run="' + id + '" aria-pressed="' + sel + '">' + runLabel(id) + "</button></th>" +
          '<td data-label="Set">' + (k === "recent" ? "recent" : "seasonal") + '</td><td data-label="Commitment block">' + c.set_at_block + '</td><td data-label="Minutes after model start">' + fmt(c.minutes_after_model_start, 1) +
          '</td><td data-label="Header hash equals chain">' + (c.status === "header_matches_chain" ? "yes" : c.status === "mismatch" ? "no, differs" : "not read") +
          '</td><td data-label="Published values reproduce hash">' + (r.recomputed_equals_header ? "yes" : "no") + '</td><td data-label="Scored hours here">' + (scored[id] === undefined ? "0" : scored[id]) + "</td></tr>";
      });
    });
    /* the stored IFS series of 06 and 18 UTC runs is shorter: say so when it caps several runs */
    var half = Object.keys(scored).filter(function (id) { return /(06|18)$/.test(id); }).map(function (id) { return scored[id]; });
    var cap = half.length ? Math.max.apply(null, half) : 0, capped = half.filter(function (n) { return n === cap; }).length;
    return h + "</tbody></table></div>" + (capped > 2 ? '<p class="table-note">' + capped + " runs that start at 06 or 18 UTC stop at " + cap + " scored hours because the IFS series stored for them ends at lead hour " + (cap - 1) + "; later lead days rest on 00 and 12 UTC runs.</p>" : "");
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
      ["File", r.file.name, "hash"]
    ];
    return "<dl class=\"kv\">" + rows.map(function (x) { return "<dt>" + esc(x[0]) + "</dt><dd" + (x[2] ? ' class="hash"' : "") + ">" + esc(x[1]) + "</dd>"; }).join("") + "</dl>";
  }

  function renderPanel() {
    var p = D.byId[S.place], panel = $("place-panel"), w = Math.floor(panel.clientWidth || 720);
    var html = '<h2 id="h-panel">' + esc(placeLabel(p)) + "</h2>" +
      '<p class="small">Latitude ' + fmt(p.latitude, 2) + ", longitude " + fmt(p.longitude, 2) + "; grid cell " + fmt(p.grid_latitude, 2) + ", " + fmt(p.grid_longitude, 2) + ". " +
      "Offset from ERA5 over all runs, lead hours 0 to 5: " + active().map(function (k) { var off = D.sets[k].scores[S.place].offset_from_era5_early_c; return esc(SETNAME[k].toLowerCase()) + ", Zeus " + sgn(off.zeus) + " °C, IFS " + sgn(off.ifs) + " °C"; }).join("; ") + ". Shown for reference; the debiased columns use offsets fitted without the scored day.</p>" +
      '<div class="verdict verdict-place">' + active().map(function (k) { return placeVerdict(S.place, k); }).join("") + "</div>" +
      "<h3>Error by lead day</h3>";
    active().forEach(function (k) {
      var lz = leadZero(S.place, k), lc = leadChart(S.place, k, lz, w);
      html += '<h4 class="setname">' + esc(setTitle(k)) + "</h4>" +
        (lz ? '<p>At the model start hour (lead hour 0) the error at this place is ' + fmt(lz.zeus) + " °C for Zeus and " + fmt(lz.ifs) + " °C for IFS (" + plural(lz.runs, "run", "runs") + "); " + (+fmt(lz.zeus) < +fmt(lz.ifs) ? "Zeus starts ahead" : +fmt(lz.ifs) < +fmt(lz.zeus) ? "IFS starts ahead" : "the two start level at two decimals") + ". Read the lead-day rows against that starting point.</p>" : "") +
        leadTable(S.place, k, lz) +
        (k === heroSet() ? '<p class="small">The chart for this set is at the top of the page.</p>' :
          '<figure><div class="chart" id="lead-chart-' + k + '">' + lc.html + "</div>" + Charts.legend([{ cls: "zeus", text: "Zeus" }, { cls: "ifs", text: "ECMWF IFS" }]) + "<figcaption>" + lc.label + "</figcaption></figure>");
    });
    html += "<h3>The same runs for every lead day</h3>";
    active().forEach(function (k) { html += '<h4 class="setname">' + esc(setTitle(k)) + "</h4>" + commonTable(S.place, k); });
    html += '<h3>Hourly values for one run</h3><div class="row-tools"><div><label for="run-sel">Run</label><select id="run-sel">' +
      active().map(function (k) {
        return '<optgroup label="' + esc(setTitle(k)) + '">' + D.sets[k].runIds.slice().reverse().map(function (id) { return '<option value="' + id + '"' + (id === S.run ? " selected" : "") + ">" + runLabel(id) + "</option>"; }).join("") + "</optgroup>";
      }).join("") + "</select></div></div>" +
      '<div id="hourly-box"></div>' +
      "<h3>Run ledger</h3><p>Each run is one miner's forecast file. Each miner put a hash of its own forecast bytes on chain about half an hour after the model start, and the ledger shows when, whether the hash printed in the published file equals it, and whether recompressing the published values gives that hash again.</p>" +
      '<div id="ledger-sum">' + ledgerSummary() + '</div><div id="ledger-box">' + ledger(S.place) + '</div><div id="detail-box"></div>';
    panel.innerHTML = html;
    $("run-sel").addEventListener("change", function (e) { setRun(e.target.value, true); });
    $("ledger-box").addEventListener("click", function (e) { var b = e.target.closest("button[data-run]"); if (b) { setRun(b.getAttribute("data-run"), true); } });
    Array.prototype.forEach.call(panel.querySelectorAll("button[data-toggle-rows]"), function (b) {
      b.addEventListener("click", function () {
        var k = b.getAttribute("data-toggle-rows"); S.showAll = !S.showAll; renderPanel();
        var nb = document.querySelector('button[data-toggle-rows="' + k + '"]'); if (nb) { nb.focus(); }
      });
    });
    renderRun();
  }
  function renderRun() {
    if (!D.points[S.run] || !D.observed[S.place]) { return; }
    var w = Math.floor($("place-panel").clientWidth || 720);
    var hr = renderHourly(S.place, S.run, w);
    $("hourly-box").innerHTML = '<p class="table-note scorenote">' + esc(hr.note) + "</p>" + '<figure><div class="chart" id="hourly-chart">' + hr.svg + "</div>" +
      Charts.legend([{ cls: "obs", text: "Observed (ERA5)" }, { cls: "zeus", text: "Zeus" }, { cls: "ifs", text: "ECMWF IFS" }]) +
      '<p class="readout" id="readout" aria-live="polite">Move over the chart, or focus it and use the arrow keys, to read one hour.</p><figcaption>' + esc(hr.summary) + "</figcaption></figure>" +
      '<details><summary>Values behind the chart</summary>' + hourlyTable(hr.rows) + "</details>";
    bindHourly();
    Array.prototype.forEach.call(document.querySelectorAll("#ledger-box tbody tr"), function (tr) {
      var b = tr.querySelector("button"), on = b.getAttribute("data-run") === S.run;
      tr.classList.toggle("sel", on); b.setAttribute("aria-pressed", on);
    });
    var sel = $("run-sel"); if (sel) { sel.value = S.run; }
    $("detail-box").innerHTML = "<details><summary>Hashes, blocks and file for " + runLabel(S.run) + "</summary>" + runDetail(S.run) + "</details>";
  }

  /* ---------- overview ---------- */
  function overviewDays() {
    var days = {};
    active().forEach(function (k) { D.ov.sets[k].lead_days.forEach(function (d) { if (d <= MAXDAY) { days[d] = true; } }); });
    return Object.keys(days).map(Number).sort(function (a, b) { return a - b; });
  }
  function overviewRows(k) {
    return D.places.map(function (p) {
      var pl = D.ov.sets[k].places[p.id], row = pl.days[String(S.overDay)], lz = pl.lead_hour_0, g0 = lz ? lz.gap : null;
      var okRow = row && row.runs >= (D.sets[k].summary.min_runs_shown_by_default || 3);
      if (!okRow) { return { p: p, name: p.name, zeus: null, ifs: null, gap: null, gapDeb: null, gap0: g0, runs: row ? row.runs : 0, st: null }; }
      var st = ovDay(k, p.id, S.overDay);
      return { p: p, name: p.name, zeus: row.zeus_mae, ifs: row.ifs_mae, gap: st.rawGap, gapDeb: st.gap, gap0: g0, runs: row.runs, st: st };
    });
  }
  function renderOverview() {
    var days = overviewDays();
    if (days.indexOf(S.overDay) < 0) { S.overDay = days[0] || 1; }
    $("over-day").innerHTML = days.map(function (d) { return '<option value="' + d + '"' + (d === S.overDay ? " selected" : "") + ">Day " + d + "</option>"; }).join("");
    var out = "";
    active().forEach(function (k) { out += overviewTable(k); });
    $("over-table").innerHTML = out;
  }
  function overviewTable(k) {
    var key = S.sortKey, dir = S.sortDir, rows = overviewRows(k), s = D.sets[k], v = VAR[s.variant];
    var has = rows.some(function (r) { return r.st; });
    if (!has) {
      return "<h3 class=\"setname\">" + esc(setTitle(k)) + "</h3><p>Fewer than " + (s.summary.min_runs_shown_by_default || 3) + " runs of this set reach lead day " + S.overDay + ", so no table is shown for it.</p>";
    }
    rows.sort(function (a, b) {
      var x = a[key], y = b[key];
      if (x === null && y === null) { return 0; } if (x === null) { return 1; } if (y === null) { return -1; }
      return (typeof x === "string" ? x.localeCompare(y) : x - y) * dir;
    });
    function th(kk, text, cls) {
      var sd = S.sortKey === kk ? (S.sortDir === 1 ? "ascending" : "descending") : "none";
      return '<th scope="col" aria-sort="' + sd + '"' + (cls ? ' class="' + cls + '"' : "") + '><button type="button" data-sort="' + kk + '">' + text + "</button></th>";
    }
    var h = '<h3 class="setname">' + esc(setTitle(k)) + '</h3><div class="scroll" role="region" tabindex="0" aria-label="All places, ' + esc(SETNAME[k]) + ', scrollable table"><table><caption>' + esc(setTitle(k)) + ", lead day " + S.overDay + ". MAE in degrees Celsius. A gap is IFS error minus Zeus error, with its 90% interval. The debiased gap removes " + v.name + " of each model, estimated from the other runs without the scored day. The lead-hour-0 gap is the raw difference at the model start hour.</caption><thead><tr>" +
      th("name", "Place", "l") + th("gapDeb", "Debiased gap (°C)<span class=\"sub\">90% interval</span>") + th("gap0", "Lead hour 0 gap (°C)") + th("gap", "Raw gap (°C)<span class=\"sub\">90% interval</span>") + th("zeus", "Zeus MAE (°C)", "zeus") + th("ifs", "IFS MAE (°C)") + th("runs", "Runs", "runs") + "</tr></thead><tbody>";
    function gp(val, ci, withCi) {
      if (val === null) { return "n/a"; }
      return sgn(val) + (withCi ? '<small class="sub">' + (ci ? ciText(ci) : "no interval") + "</small>" : "");
    }
    rows.forEach(function (r) {
      var tag = r.st && r.st.cls === "unclear" ? ' class="unclear"' : "";
      h += '<tr><th scope="row"><a href="?place=' + r.p.id + '" data-place="' + r.p.id + '">' + esc(r.p.name) + "</a> <small>" + esc(r.p.country) + "</small></th><td" + tag + ">" + (r.st ? gp(r.gapDeb, r.st.ci, true) + (r.st.cls === "unclear" ? '<small class="sub">includes 0</small>' : "") + (r.gapDeb - r.gap > 0.05 ? '<small class="sub">towards Zeus vs raw</small>' : "") : "n/a") + "</td><td>" + gp(r.gap0, null, false) + "</td><td>" + (r.st ? gp(r.gap, r.st.rawCi, true) : "n/a") + '</td><td class="zeus">' + fmt(r.zeus) + "</td><td>" + fmt(r.ifs) + '</td><td class="runs">' + r.runs + "</td></tr>";
    });
    return h + "</tbody></table></div>";
  }
  function initOverview() {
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
  }

  /* ---------- prose computed from the data ---------- */
  function sd(xs) { var m = 0, q = 0; xs.forEach(function (x) { m += x; }); m /= xs.length; xs.forEach(function (x) { q += (x - m) * (x - m); }); return Math.sqrt(q / xs.length); }
  function present(x) { return x !== null && x !== undefined && isFinite(x); }
  /* spread of hourly values in 72-hour windows, seasonal runs: smooth forecasts win on absolute error */
  function smoothFacts() {
    var out = [];
    [["days 1 to 3", 0], ["days 7 to 9", 144], ["days 13 to 15", 288]].forEach(function (w) {
      var a = { z: 0, i: 0, o: 0, n: 0 };
      D.sets.seasonal.runIds.forEach(function (id) {
        var pt = D.points[id], st = Date.parse(pt.model_start_utc);
        D.places.forEach(function (p) {
          var z = [], f = [], o = [], ok = true;
          for (var h = w[1]; h < w[1] + 72 && ok; h++) {
            var zv = pt.zeus[p.id][h], iv = pt.ifs[p.id][h], ov = obsAt(p.id, new Date(st + h * 3600000).toISOString().slice(0, 16));
            if (present(zv) && present(iv) && present(ov)) { z.push(zv); f.push(iv); o.push(ov); } else { ok = false; }
          }
          if (ok) { a.z += sd(z); a.i += sd(f); a.o += sd(o); a.n++; }
        });
      });
      if (a.n) { out.push({ name: w[0], z: a.z / a.n, i: a.i / a.n, o: a.o / a.n }); }
    });
    return out;
  }
  function smoothLimit() {
    if (!D.smoothReady) { return "<li>Smoother forecasts score better on mean absolute error as the lead grows. The figures behind this statement come from the hourly values of every seasonal run at every place; they are loaded and computed when this section is opened.</li>"; }
    var f = smoothFacts();
    if (f.length < 2) { return ""; }
    var last = f[f.length - 1];
    return "<li>Smoother forecasts score better on mean absolute error as the lead grows. On the seasonal runs, the average standard deviation of hourly temperature inside a 72-hour window (Zeus, IFS, ERA5) is " + f.map(function (r) { return fmt(r.z) + ", " + fmt(r.i) + ", " + fmt(r.o) + " on " + r.name; }).join("; ") +
      ". By " + last.name + " Zeus has lost about " + fmt((1 - last.z / last.o) * 100, 0) + "% of the observed variability and IFS about " + fmt((1 - last.i / last.o) * 100, 0) + "%. This page does not test whether that explains the growth of the gap at long leads.</li>";
  }
  function minerNote() {
    var rs = D.ov.reproduction_summary, bm = rs.by_miner, g = minerGroups(bm);
    return (rs.by_set.check_only && rs.by_set.check_only.checked ? "With the " + rs.by_set.check_only.checked + " spot checks outside both sets, " : "") + rs.checked_runs + " checked runs come from " + plural(bm.length, "miner key", "miner keys") + ": " + g.all.length + " reproduced in every checked run, " + g.none.length + " in none and " + g.changes.length + " in some. " + "The cause is not established.";
  }
  function minerGroups(bm) {
    return { all: bm.filter(function (m) { return m.pattern === "all"; }), none: bm.filter(function (m) { return m.pattern === "none"; }), changes: bm.filter(function (m) { return m.pattern === "changes"; }) };
  }
  function loadSmooth() {
    var jobs = D.places.map(function (p) { return ensureObserved(p.id); });
    D.sets.seasonal.runIds.forEach(function (id) { jobs.push(ensureRun(id)); });
    return Promise.all(jobs).then(function () { D.smoothReady = true; renderLimits(); });
  }
  function recentDays() { var d = {}; D.sets.recent.runIds.forEach(function (r) { d[runDate(r)] = 1; }); return Object.keys(d).length; }
  function renderLimits() {
    var all = Object.keys(D.runs), f = hashFacts(all), ids = {}, nmin = Infinity, nmax = -Infinity;
    SETS.forEach(function (k) { ids[k] = hashFacts(D.sets[k].runIds); });
    all.forEach(function (id) { var m = D.runs[id].commitment.minutes_after_model_start; nmin = Math.min(nmin, m); nmax = Math.max(nmax, m); });
    var rs = D.sets.recent, ss = D.sets.seasonal, d1r = rs.summary.by_lead_day[0], d1s = ss.summary.by_lead_day[0];
    var srcText = Object.keys(f.src).map(function (k) { return f.src[k] + " from the " + k; }).join(", ");
    var rsum = D.ov.reproduction_summary, tied = rsum.reproduced + " of " + rsum.checked_runs, notTied = rsum.not_reproduced;
    $("limits-sum").innerHTML = "Three main limits: ERA5 is the truth here and favours Zeus, and much of the raw gap is already there at lead hour 0; a commitment is made about " + fmt(nmin, 0) + " to " + fmt(nmax, 0) + " minutes after the model start, not before the weather; and for " + notTied + " of " + rsum.checked_runs + " checked runs the published values are not tied to the hash printed in the file.";
    var h = "<h3>What it shows</h3><ul>" +
      "<li>For each place, the mean absolute error of Zeus and of IFS against ERA5 by lead day, with the number of runs and hours behind every row and a 90% interval on the gap.</li>" +
      "<li>The header hash of the published file equals the miner's on-chain commitment for " + f.chain + " of " + f.n + " runs (" + srcText + "). The commitments were set between " + fmt(nmin, 1) + " and " + fmt(nmax, 1) + " minutes after the model start.</li>" +
      "<li>Across all " + rs.summary.places + " places, lead day 1 on the " + rs.runIds.length + " recent runs: lead-hour-0 error " + fmt(rs.summary.lead_hour_0.zeus_mae_c) + " °C for Zeus and " + fmt(rs.summary.lead_hour_0.ifs_mae_c) + " °C for IFS, lead day 1 error " + fmt(d1r.zeus_mae_c) + " and " + fmt(d1r.ifs_mae_c) + ", and with an offset that depends on the hour of day removed (estimated from the other runs) " + fmt(d1r.zeus_mae_debiased_diurnal_c) + " and " + fmt(d1r.ifs_mae_debiased_diurnal_c) + ". On the " + ss.runIds.length + " seasonal runs, lead hour 0 is " + fmt(ss.summary.lead_hour_0.zeus_mae_c) + " and " + fmt(ss.summary.lead_hour_0.ifs_mae_c) + ", lead day 1 is " + fmt(d1s.zeus_mae_c) + " and " + fmt(d1s.ifs_mae_c) + ", and lead day " + ss.summary.common_run_set.through_lead_day + " (the " + ss.summary.common_run_set.runs.length + " runs that reach it) is " + fmt(ss.summary.common_run_set.by_lead_day[ss.summary.common_run_set.through_lead_day - 1].zeus_mae_c) + " and " + fmt(ss.summary.common_run_set.by_lead_day[ss.summary.common_run_set.through_lead_day - 1].ifs_mae_c) + ".</li></ul>" +
      "<h3>What it does not show</h3><ul>" +
      "<li>A commitment shows when the miner fixed the hash of its own forecast bytes, about " + fmt(nmin, 0) + " to " + fmt(nmax, 0) + " minutes after the model start. It does not by itself tie the values shown here to that hash (next point), and it is not a record made before the weather happened.</li>" +
      "<li>Across all " + rsum.checked_runs + " checked runs (see \u201cCan anyone check these files?\u201d), the published values are tied to the hash printed in the file (for every run read against the chain, the on-chain commitment) for " + tied + " and not for the other " + notTied + ". Recompressing the published values reproduced the committed hash for " + rsum.by_set.seasonal.reproduced + " of " + rsum.by_set.seasonal.checked + " seasonal runs and for " + rsum.by_set.recent.reproduced + " of " + rsum.by_set.recent.checked + " recent runs. " + minerNote() + " The miner hashes its own compressed bytes, which are not published (per-run attempts are in <a href=\"data/runs.json\">runs.json</a> for the scored runs and in <a href=\"https://github.com/bongbongcrypto/hindsight/tree/main/data/hash-matrix\">data/hash-matrix/</a> for the spot checks and the wider settings matrices). A header that equals the chain does not say the values are untouched.</li>" +
      "<li>Much of the raw gap between Zeus and IFS is already there at the model start hour (lead hour 0): for IFS that hour is its analysis, for Zeus the first hour of its output, and this page does not establish how either is made. IFS is read in its own grid cell and compared with ERA5, and Zeus is trained on ERA5, which favours Zeus when ERA5 is the truth. Compare the lead-hour-0 row with the lead-day rows and use the debiased and same-runs numbers.</li>" +
      smoothLimit() +
      "<li>ERA5 is a reanalysis, not a station measurement, and a grid cell is about 25 km wide. Only 2 m temperature is scored. Few runs and few days stand behind each place, so differences of a few tenths of a degree are within the spread of weather; the intervals show part of that spread, but they resample runs as if independent, runs six hours apart share weather, they hold each offset fixed (the uncertainty of estimating it is not in them), and a place row resamples all runs of the set, including those that do not reach that lead day.</li>" +
      "<li>The recent set covers " + plural(recentDays(), "day", "days") + " of start times, so it is a few weather situations, not a season. The seasonal set has one 00 UTC run a week from June to November, so its debiased offset is fitted on valid hours 0 to 5 UTC only; at lead day 1 that constant does not help IFS (raw " + fmt(d1s.ifs_mae_c) + " °C, constant offset " + fmt(d1s.ifs_mae_debiased_c) + " °C).</li>" +
      "<li>Zeus values in the published files are stored at reduced precision (steps of 0.125 to 0.25 K), so rounding changes an hourly error by at most about 0.125 K; the effect on a mean is far smaller, and that precision belongs to the committed forecast itself.</li>" +
      "<li>The Zeus team publishes its own benchmarks. This page is an independent, per-place view from open data.</li></ul>";
    $("limits-body").innerHTML = h;
  }
  function renderWitness() {
    var sn = D.snaps, first = sn[0], last = sn[sn.length - 1];
    var ent = sn.map(function (x) { return x.entries; }), cc = {};
    sn.forEach(function (x) { var k = x.crosscheck || "key set only (older format)"; cc[k] = (cc[k] || 0) + 1; });
    var due = firstDue(), sr = snapshotRuns();
    var h = "<p>Miners on subnet 18 commit a hash of their prediction for each run, and the chain keeps only the latest commitment per miner. The public RPC of subnet 19 serves state for roughly the last 100 blocks, so an older commitment cannot be read back through it. A scheduled job therefore records the commitments as they stand and keeps them in the repository.</p>" +
      "<p>" + plural(sn.length, "snapshot", "snapshots") + " so far, blocks " + first.block + " to " + last.block + ", chain time " + utc(first.time) + " to " + utc(last.time) + ", " + Math.min.apply(null, ent) + " to " + Math.max.apply(null, ent) + " commitments in each. Cross-check against the archive node: " +
      Object.keys(cc).map(function (k) { return cc[k] + " " + k; }).join(", ") + ". " + (sr.used === 0 ? "None of the " + sr.total + " scored runs uses a snapshot yet: all were read from the archive node, because the snapshots started after those runs. The first run a snapshot covers should be published around " + due + " (expected, not yet done)." : plural(sr.used, "scored run uses a snapshot", "scored runs use a snapshot") + " as its source; the others were read from the archive node, because no snapshot holds their commitment: they ran before the snapshots started, or their commitment cycle fell between two samples.") + "</p>" +
      "<p>Each snapshot holds the block number and hash, the chain time, and for every commitment the storage key, the account, the raw value and the decoded fields. A snapshot is not backfilled: the job samples when it runs, which is not every hour, and a commitment cycle that falls between samples is lost because the endpoint no longer has the state; runs from such cycles fall back to the archive node. The witness shows what the chain held at the sampled blocks. It does not show forecast quality, and a commitment set and overwritten between two samples is not seen.</p>";
    h += '<div class="scroll" role="region" tabindex="0" aria-label="Commitment snapshots, scrollable table"><table><caption>Snapshots in the repository, newest first.</caption><thead><tr><th class="l" scope="col">Chain time</th><th scope="col">Cross-check</th><th scope="col">Block</th><th scope="col">Commitments</th><th scope="col">File</th></tr></thead><tbody>';
    sn.slice().reverse().forEach(function (x) {
      h += '<tr><th scope="row">' + utc(x.time) + "</th><td>" + esc(x.crosscheck || "key set only") + "</td><td>" + x.block + "</td><td>" + x.entries + '</td><td><a href="data/commitments/' + esc(x.file) + '">' + esc(x.file) + "</a></td></tr>";
    });
    $("witness-body").innerHTML = h + "</tbody></table></div>";
  }

  /* ---------- can anyone check these files ---------- */
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var DAY = 86400000;
  function reproChecks() {
    var rows = D.ov.reproduction, rs = D.ov.reproduction_summary;
    return { rows: rows, rs: rs, chain: rows.filter(function (r) { return r.header_equals_chain; }).length };
  }
  function reproWord(r) { return r.recipe_reproduced ? "reproduced" : "not reproduced"; }
  function chainWord(r) { return r.header_equals_chain === true ? "equals the chain commitment" : r.header_equals_chain === false ? "differs from the chain commitment" : "not read"; }
  function renderRepro() {
    var c = reproChecks(), rows = c.rows, box = $("repro-chart");
    if (!rows.length) { box.innerHTML = '<p class="small">No checked runs in data/overview.json.</p>'; return; }
    var W = Math.max(300, Math.floor(box.clientWidth || 640)), narrow = W < 520, wide = W >= 600, gut = wide ? 160 : 0;
    var times = rows.map(function (r) { return Date.parse(r.model_start_utc); });
    var d0 = new Date(Math.min.apply(null, times)), t0 = Date.UTC(d0.getUTCFullYear(), d0.getUTCMonth(), 1);
    var recent = rows.filter(function (r) { return r.set === "recent"; });
    var zs = recent.length ? Math.floor(Math.min.apply(null, recent.map(function (r) { return Date.parse(r.model_start_utc); })) / DAY) * DAY : null;
    var tEnd = Math.ceil((Math.max.apply(null, times) + 1) / DAY) * DAY;
    var xl = 8 + gut, xr = W - 8, brk = zs === null ? 0 : 14, pw = xr - xl - brk, wB = zs === null ? 0 : pw * (narrow ? 0.4 : 0.2), wA = pw - wB;
    var endA = zs === null ? tEnd : zs;
    if (zs === null) { var de = new Date(tEnd); endA = Date.UTC(de.getUTCFullYear(), de.getUTCMonth() + 1, 1); }
    function X(t) { return t < endA || zs === null ? xl + (t - t0) / (endA - t0) * wA : xl + wA + brk + (t - zs) / (tEnd - zs) * wB; }
    var lanes = c.rs.by_miner.map(function (m) { return [m.miner_hotkey, m.miner_short + "  " + m.reproduced + " of " + m.checked, m, "Miner " + m.miner_short + ", " + m.reproduced + " of " + plural(m.checked, "run", "runs") + (m.checked === 1 ? " reproduces" : " reproduce")]; });
    lanes.push(["chain", "Header hash = chain", null, "Header hash equals the chain commitment"]);
    var rowH = wide ? 30 : 52, top = 4, laneTop = top + 18, H = laneTop + lanes.length * rowH + 40, ay = laneTop + lanes.length * rowH;
    var g = '<text class="lane" x="8" y="' + (top + 10) + '">Miner key, reproduced of checked</text>';
    var ticks = [];
    for (var m = t0; m < endA; ) { ticks.push([m, MONTHS[new Date(m).getUTCMonth()]]); var dm = new Date(m); m = Date.UTC(dm.getUTCFullYear(), dm.getUTCMonth() + 1, 1); }
    if (zs !== null) { for (var d = zs, i = 1; d < tEnd; d += DAY, i++) { ticks.push([d, i === 1 ? MONTHS[new Date(d).getUTCMonth()] + " " + new Date(d).getUTCDate() : String(new Date(d).getUTCDate())]); } }
    ticks.forEach(function (tk) {
      var x = X(tk[0]).toFixed(1);
      g += '<line class="gr" x1="' + x + '" x2="' + x + '" y1="' + laneTop + '" y2="' + ay + '"/><text x="' + x + '" y="' + (ay + 16) + '" text-anchor="' + (tk[0] === t0 ? "start" : "middle") + '">' + esc(tk[1]) + "</text>";
    });
    g += '<path class="ax" d="M' + xl + " " + ay + "H" + (xl + wA) + '"/>';
    g += '<text x="' + xl + '" y="' + (ay + 30) + '">' + new Date(t0).getUTCFullYear() + "</text>";
    if (zs !== null) {
      var bx = xl + wA + brk / 2;
      g += '<path class="ax" d="M' + (xl + wA + brk) + " " + ay + "H" + xr + '"/><path class="ax" d="M' + (bx - 5) + " " + (ay + 4) + "l4 -8M" + (bx + 1) + " " + (ay + 4) + 'l4 -8"/>';
    }
    var sz = narrow ? 7 : 8;
    lanes.forEach(function (ln, li) {
      var y0 = laneTop + li * rowH, cy = wide ? y0 + rowH / 2 : y0 + 28;
      if (wide) { g += '<line class="gr" x1="' + xl + '" x2="' + xr + '" y1="' + (cy + 0.5) + '" y2="' + (cy + 0.5) + '"/><text class="lane" x="8" y="' + (cy + 4) + '"><title>' + esc(ln[3]) + "</title>" + esc(ln[1]) + "</text>"; }
      else { g += '<line class="gr" x1="8" x2="' + xr + '" y1="' + (y0 + 0.5) + '" y2="' + (y0 + 0.5) + '"/><text class="lane" x="8" y="' + (y0 + 16) + '"><title>' + esc(ln[3]) + "</title>" + esc(ln[1]) + "</text>"; }
      rows.forEach(function (r) {
        var x = X(Date.parse(r.model_start_utc)), yes = r.recipe_reproduced, tip = "Run " + runLabel(r.run) + " (" + r.set.replace("_", " ") + " set), miner " + r.miner_short + ": recipe " + reproWord(r) + "; header hash " + chainWord(r);
        if (ln[0] === "chain") {
          var ch = r.header_equals_chain, cls = ch === true ? "h-yes" : "h-no";
          g += "<g><title>" + esc(tip) + "</title>" + (ch === null ? '<circle class="h-no" cx="' + x.toFixed(1) + '" cy="' + cy + '" r="2"/>' : '<rect class="' + cls + '" x="' + (x - 1.5).toFixed(1) + '" y="' + (cy - 7) + '" width="3" height="14"/>') + "</g>";
          return;
        }
        if (r.miner_hotkey !== ln[0]) { return; }
        var cl = yes ? "m-yes" : "m-no", sh;
        if (r.set === "seasonal") { sh = '<circle class="' + cl + '" cx="' + x.toFixed(1) + '" cy="' + cy + '" r="' + (sz / 2 + 1.5) + '"/>'; }
        else if (r.set === "recent") { sh = '<rect class="' + cl + '" x="' + (x - sz / 2).toFixed(1) + '" y="' + (cy - sz / 2) + '" width="' + sz + '" height="' + sz + '"/>'; }
        else { sh = '<path class="' + cl + '" d="M' + x.toFixed(1) + " " + (cy - 6) + "l6 11h-12z"+ '"/>'; }
        g += "<g><title>" + esc(tip) + "</title>" + sh + "</g>";
      });
    });
    var rs = c.rs;
    var label = "Strip of " + rows.length + " checked runs, one row per miner key (" + c.rs.by_miner.length + " keys), from " + MONTHS[new Date(t0).getUTCMonth()] + " to " + MONTHS[new Date(tEnd - 1).getUTCMonth()] + ". The recipe reproduces the hash printed in the file for " + rs.reproduced + " and does not for " + rs.not_reproduced + ". Header hash equals the chain commitment for " + c.chain + " of " + rows.length + ". The table below lists every run.";
    box.innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '" width="' + W + '" height="' + H + '" role="img" aria-label="' + esc(label) + '">' + g + "</svg>";
    var sw = function (inner) { return '<svg class="chart" viewBox="0 0 14 14" width="14" height="14" aria-hidden="true">' + inner + "</svg>"; };
    var hasNR = rows.some(function (r) { return r.header_equals_chain === null; }), hasDiff = rows.some(function (r) { return r.header_equals_chain === false; });
    var leg = [
      [sw('<circle class="m-yes" cx="7" cy="7" r="5"/>'), "filled: the recipe reproduces the hash printed in the file"],
      [sw('<circle class="m-no" cx="7" cy="7" r="5"/>'), "hollow: it does not"],
      [sw('<circle class="m-sh" cx="7" cy="7" r="5"/>'), "circle: seasonal set"],
      [sw('<rect class="m-sh" x="3" y="3" width="8" height="8"/>'), "square: recent set"]
    ];
    if (rows.some(function (r) { return r.set === "check_only"; })) { leg.push([sw('<path class="m-sh" d="M7 1.5l6 11h-12z"/>'), "triangle: spot check outside both sets"]); }
    leg.push([sw('<rect class="h-yes" x="5.5" y="1" width="3" height="12"/>'), "tick row: header hash equals the chain commitment"]);
    if (hasDiff) { leg.push([sw('<rect class="h-no" x="5.5" y="1" width="3" height="12"/>'), "hollow tick: header hash differs from the chain"]); }
    if (hasNR) { leg.push([sw('<circle class="h-no" cx="7" cy="7" r="2.5"/>'), "small dot: header hash not read"]); }
    $("repro-legend").innerHTML = leg.map(function (it) { return "<li>" + it[0] + "<span>" + esc(it[1]) + "</span></li>"; }).join("");
    var brkTxt = zs === null ? "" : "The time axis is linear from " + runDate(runIdOf(t0)) + " to " + runDate(runIdOf(zs)) + " and then broken: the right part spreads the " + plural(Math.round((tEnd - zs) / DAY), "day", "days") + " of the recent set so that each of its runs has its own mark.";
    var oldNote = document.querySelector("#check .repro-note"); if (oldNote) { oldNote.parentNode.removeChild(oldNote); }
    if (brkTxt) { $("repro-legend").insertAdjacentHTML("afterend", '<p class="small repro-note">' + esc(brkTxt) + "</p>"); }
    renderReproText(c);
    var h = '<div class="scroll" role="region" tabindex="0" aria-label="Checked runs, scrollable table"><table><caption>Every checked run, newest first.</caption><thead><tr><th class="l" scope="col">Run start</th><th class="l" scope="col">Set</th><th class="l" scope="col">Recipe reproduces the hash</th><th class="l" scope="col">Header hash vs chain</th><th class="l" scope="col">Miner</th></tr></thead><tbody>';
    rows.slice().reverse().forEach(function (r) {
      h += '<tr><th scope="row">' + runLabel(r.run) + '</th><td class="l">' + esc(r.set.replace("_", " ")) + '</td><td class="l">' + (r.recipe_reproduced ? "yes" : "no") + '</td><td class="l">' + (r.header_equals_chain === true ? "equal" : r.header_equals_chain === false ? "differs" : "not read") + '</td><td class="l">' + esc(r.miner_short) + "</td></tr>";
    });
    $("repro-table").innerHTML = h + "</tbody></table></div>";
  }
  function runStartOf(r) { return r.slice(0, 4) + "-" + r.slice(4, 6) + "-" + r.slice(6, 8) + "T" + r.slice(8, 10) + ":00:00Z"; }
  function runIdOf(t) { var d = new Date(t).toISOString(); return d.slice(0, 4) + d.slice(5, 7) + d.slice(8, 10) + d.slice(11, 13); }
  /* per miner key, from reproduction_summary.by_miner in data/overview.json */
  function minerText(c) {
    var bm = c.rs.by_miner;
    return "Per miner key, reproduced of checked: " + bm.map(function (m) { return m.miner_short + " " + m.reproduced + " of " + m.checked; }).join("; ") + ". The same key can be checked in the seasonal set, the recent set and the spot checks.";
  }
  function keysWord(n) { return plural(n, "key", "keys"); }
  function minerClause(c) {
    var rs = c.rs, rows = c.rows, first = rs.first_not_reproduced_run;
    if (!first) { return ""; }
    var okRuns = rows.filter(function (r) { return r.recipe_reproduced; }).map(function (r) { return r.run; }).sort();
    if (!okRuns.length) { return " No checked run reproduces."; }
    var hasBefore = rows.some(function (r) { return r.run < first; });
    var win = rows.filter(function (r) { return r.run >= first; }), lastRep = okRuns[okRuns.length - 1];
    var after = rows.filter(function (r) { return r.run > lastRep; });
    var lead = hasBefore ? " Every checked run before " + runLabel(first) + " reproduces. From then on," : " From " + runLabel(first) + ",";
    if (!win.some(function (r) { return r.recipe_reproduced; })) { return lead + " no checked run does."; }
    var keys = {}, order = [];
    win.forEach(function (r) { if (!keys[r.miner_hotkey]) { keys[r.miner_hotkey] = { short: r.miner_short, ok: [], no: [] }; order.push(r.miner_hotkey); } keys[r.miner_hotkey][r.recipe_reproduced ? "ok" : "no"].push(r.run); });
    var all = [], none = [], parts = [];
    order.forEach(function (h) {
      var m = keys[h]; m.ok.sort(); m.no.sort();
      if (!m.no.length) { all.push(h); } else if (!m.ok.length) { none.push(h); }
    });
    if (all.length) { parts.push("every checked run of " + keysWord(all.length) + " reproduces"); }
    if (none.length) { parts.push("no checked run of " + keysWord(none.length) + " does"); }
    order.forEach(function (h) {
      var m = keys[h]; if (all.indexOf(h) >= 0 || none.indexOf(h) >= 0) { return; }
      var lastOk = m.ok[m.ok.length - 1], nextNo = m.no.filter(function (x) { return x > lastOk; })[0];
      parts.push(nextNo && m.no.every(function (x) { return x < m.ok[0] || x > lastOk; }) ? m.short + " reproduces up to " + runLabel(lastOk) + " and not from " + runLabel(nextNo) : m.short + " reproduces in " + m.ok.length + " of " + plural(m.ok.length + m.no.length, "run", "runs"));
    });
    var last = parts.pop(), list = parts.length ? parts.join(", ") + (parts.length > 1 ? "," : "") + " and " + last : last;
    var rec = after.filter(function (r) { return r.set === "recent"; }).length;
    return lead + " runs of some miner keys reproduce and runs of others do not: " + list + "." + (after.length ? " No checked run after " + runLabel(lastRep) + " reproduces (" + plural(after.length, "run", "runs") + (rec ? ", " + rec + " of them in the recent set" : "") + ")." : "");
  }
  function float16Text(rows) {
    var fails = rows.filter(function (r) { return !r.recipe_reproduced && r.float16_inexact_values !== null && r.float16_inexact_values !== undefined; });
    var oks = rows.filter(function (r) { return r.recipe_reproduced && r.float16_inexact_values !== null && r.float16_inexact_values !== undefined; });
    var unmeasured = rows.length - fails.length - oks.length;
    var failAll = rows.filter(function (r) { return !r.recipe_reproduced; }).length, okAll = rows.length - failAll;
    if (!fails.length) { return ""; }
    var bad = fails.filter(function (r) { return r.float16_inexact_values > 0; }).length, badOk = oks.filter(function (r) { return r.float16_inexact_values > 0; }).length;
    var scope = fails.length + " of the " + failAll + " failing runs" + (oks.length ? " and " + oks.length + " of the " + okAll + " that reproduce" : "");
    var t = " Measured on the runs in runs.json (" + scope + "): " + (bad || badOk ?
      [bad ? bad + " of the " + fails.length + " failing runs" : "", badOk ? badOk + " of the " + oks.length + " runs that reproduce" : ""].filter(Boolean).join(" and ") + " hold stored values that are not exact float16 values." :
      "every stored value is exactly a float16 value.");
    var spot = unmeasured && rows.filter(function (r) { return !((r.recipe_reproduced ? oks : fails).indexOf(r) >= 0); }).every(function (r) { return r.set === "check_only"; });
    return t + (unmeasured ? (spot ? " The " + plural(unmeasured, "spot check was", "spot checks were") : " " + plural(unmeasured, "checked run was", "checked runs were")) + " not measured." : "");
  }
  function renderReproText(c) {
    var rs = c.rs, n = c.rows.length, bs = rs.by_set, read = c.rows.filter(function (r) { return r.header_equals_chain !== null; }).length, notRead = n - read;
    var chain = (c.chain === read ? "For every one of the " + read + " runs read against the chain, the hash printed in the file equals the miner\u2019s on-chain commitment" : "The hash printed in the file equals the miner\u2019s on-chain commitment for " + c.chain + " of the " + read + " runs read against the chain") + (notRead ? "; the " + plural(notRead, "spot check was", "spot checks were") + " only recompressed" : "") + ".";
    var recipe = "Applying the Zeus team\u2019s published verification recipe (recompress the values, sha256 with the miner hotkey) reproduces the hash printed in the file for " + rs.reproduced + " of " + n + " checked runs." + minerClause(c) +
      " The runs are a sample (the " + bs.seasonal.checked + " weekly seasonal runs, the " + bs.recent.checked + " recent runs" + (bs.check_only.checked ? " and " + bs.check_only.checked + " extra checks" : "") + ") and the cause is not established.";
    $("check-lead").textContent = chain + " " + recipe;
    var rdays = {}; c.rows.filter(function (r) { return r.set === "recent"; }).forEach(function (r) { rdays[runDate(r.run)] = 1; });
    var nd = Object.keys(rdays).length;
    var sampled = "Checked runs by set: " + plural(bs.seasonal.checked, "seasonal run", "seasonal runs") + " (the weekly 00 UTC runs; " + bs.seasonal.reproduced + " reproduce, " + bs.seasonal.not_reproduced + " do not), " + plural(bs.recent.checked, "run", "runs") + " of the recent set, which spans " + plural(nd, "day", "days") + " (" + bs.recent.reproduced + " reproduce)" + (bs.check_only.checked ? ", and " + plural(bs.check_only.checked, "spot check", "spot checks") + " outside both sets (" + bs.check_only.reproduced + " reproduce)" : "") + "." + float16Text(c.rows);
    var fix = "What would make every file checkable: a commitment to a hash of the uncompressed float16 values, or publication of the committed bytes.";
    $("check-text").innerHTML = "<p>" + esc(sampled) + "</p><p>" + esc(minerText(c)) + "</p><p>" + esc(fix) + '</p><p class="small">' + matrixText(c.rows) + ' Recipe sources: <a href="https://github.com/Orpheus-AI/Zeus">github.com/Orpheus-AI/Zeus</a> (zeus/utils/compression.py) and the dataset\u2019s trustless_verification_tutorial.ipynb on <a href="https://huggingface.co/datasets/orpheus-zeus/Zeus-API-forecasts">huggingface.co/datasets/orpheus-zeus/Zeus-API-forecasts</a>. Per-run results and the settings tried: <a href="data/overview.json">data/overview.json</a>, <a href="data/runs.json">data/runs.json</a> and <a href="https://github.com/bongbongcrypto/hindsight/tree/main/data/hash-matrix">data/hash-matrix/</a>.</p>';
  }
  /* what the files in data/hash-matrix/ cover, from the rows that cite them */
  function matrixText(rows) {
    var cited = rows.filter(function (r) { return r.source.some(function (x) { return x.indexOf("data/hash-matrix/") === 0; }); });
    var m = cited.filter(function (r) { return r.blosc2_versions.length > 1 || r.variants_tried.length > 0; });
    if (!m.length) { return ""; }
    /* a setting is the array layout, threads and compressor settings; the blosc2 version is named on its own */
    var key = function (v) { return [v.array, v.threads, v.settings].join("|"); };
    var parts = m.map(function (r) {
      var hit = r.variants_tried.some(function (v) { return v.equals_header; }), n = r.variants_tried.length, distinct = {};
      r.variants_tried.forEach(function (v) { distinct[key(v)] = 1; });
      var nd = Object.keys(distinct).length;
      return runLabel(r.run) + " (" + plural(r.blosc2_versions.length, "blosc2 version", "blosc2 versions") + (n ? ", " + (nd < n ? plural(n, "other attempt", "other attempts") + " covering " + plural(nd, "setting", "settings") : plural(n, "other setting", "other settings") + " tried") + ", " + (hit ? "some matched" : "none matched") : "") + "; the recipe " + (r.recipe_reproduced ? "reproduces" : "does not reproduce") + " the hash)";
    });
    /* every other checked run: the recipe alone, or the recipe plus a few settings */
    var rest = rows.filter(function (r) { return m.indexOf(r) < 0; }), extra = rest.filter(function (r) { return r.variants_tried.length; });
    var labels = {}; extra.forEach(function (r) { r.variants_tried.forEach(function (v) { labels[String(v.array || "as_stored").replace(/_/g, " ") + (v.threads ? ", " + plural(v.threads, "thread", "threads") : "") + (v.settings ? ", " + v.settings : "")] = 1; }); });
    var lab = Object.keys(labels), exHit = extra.some(function (r) { return r.variants_tried.some(function (v) { return v.equals_header; }); });
    var restText = !rest.length ? "" : " The other " + plural(rest.length, "run was", "runs were") + " checked with the recipe" + (extra.length ? "; " + extra.length + " of them also with " + (lab.length === 1 ? "one other setting (" + lab[0] + ")" : "other settings") + ", " + (exHit ? "some matched" : "none matched") : " only") + ".";
    return "Wider settings matrices were run on " + plural(m.length, "run", "runs") + ": " + parts.join("; ") + "." + restText;
  }

  /* ---------- state and routing ---------- */
  function defaultRun() {
    var ids = D.sets[active()[0]].runIds, best = ids[ids.length - 1], bh = -1;
    ids.forEach(function (id) { var h = D.runs[id].scoring.scored_hours_max_over_places; if (h >= bh) { bh = h; best = id; } });
    return best;
  }
  function setRun(run, push) {
    if (!D.runs[run] || activeRunIds().indexOf(run) < 0) { run = defaultRun(); }
    ensureRun(run).then(function () { S.run = run; renderRun(); if (push) { writeUrl(true); } }).catch(showError);
  }
  function writeUrl(replace) {
    var q = "?place=" + S.place + (S.sample !== "recent" ? "&sample=" + S.sample : "") + (S.run !== defaultRun() ? "&run=" + S.run : "");
    history[replace ? "replaceState" : "pushState"](null, "", q);
  }
  function showError(err) {
    $("status").innerHTML = '<span class="err">Could not load the data files: ' + esc(err.message) + ". Serve the repository root over HTTP, for example with python -m http.server.</span>";
    $("numbers-details").open = true;
  }
  /* read the files of the chosen place and run, then draw the chart and the place panel */
  function loadPlace(opts) {
    var id = S.place, run = S.run;
    renderHeroChart();
    if (!placeLoaded(id)) { $("place-panel").innerHTML = '<p class="small">Loading the data for ' + esc(D.byId[id].name) + ".</p>"; }
    /* let the loading line paint first; the timer covers tabs where frames are paused (hidden or background) */
    var later = placeLoaded(id) ? Promise.resolve() : new Promise(function (go) { var done = false, f = function () { if (!done) { done = true; setTimeout(go, 0); } }; requestAnimationFrame(f); setTimeout(f, 200); });
    return later.then(function () { return Promise.all([ensurePlace(id), ensureRun(run)]); }).then(function () {
      if (S.place !== id || S.run !== run) { return; }
      renderPanel();
      if (opts && opts.focus) { var h = $("h-panel"); h.setAttribute("tabindex", "-1"); h.focus(); h.scrollIntoView({ block: "start" }); }
    }).catch(showError);
  }
  function renderSample() {
    renderSampler(); renderHero(); renderVerdict(); renderMapLegend(); renderMap(); renderOverview();
  }
  function setSample(s, opts) {
    opts = opts || {};
    if (SETS.indexOf(s) < 0 && s !== "all") { s = "recent"; }
    S.sample = s; S.showAll = false;
    if (!S.run || activeRunIds().indexOf(S.run) < 0) { S.run = defaultRun(); }
    renderSample(); loadPlace();
    if (opts.url !== false) { writeUrl(true); }
  }
  function setPlace(id, opts) {
    opts = opts || {};
    if (!D.byId[id]) { id = DEFAULT_PLACE; }
    S.place = id; $("place-select").value = id; renderGroups(); renderMap();
    document.title = placeLabel(D.byId[id]) + " | Hindsight: SN18 Zeus forecasts against observed weather";
    if (opts.url !== false) { writeUrl(opts.replace); }
    return loadPlace(opts);
  }
  function fromUrl() {
    var q = new URLSearchParams(location.search), pl = q.get("place"), run = q.get("run"), sm = q.get("sample");
    S.sample = sm === "all" || SETS.indexOf(sm) >= 0 ? sm : "recent";
    S.run = run && D.runs[run] && activeRunIds().indexOf(run) >= 0 ? run : defaultRun();
    var known = pl && D.byId[pl];
    renderSampler(); renderHero(); renderVerdict(); renderMapLegend(); renderOverview();
    var done = setPlace(known ? pl : DEFAULT_PLACE, { url: false });
    if (pl && !known) {
      $("status").insertAdjacentHTML("beforeend", " The place \"" + esc(pl) + "\" is not one of the presets, so " + esc(D.byId[DEFAULT_PLACE].name) + " is shown.");
    }
    return done;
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
    $("place-select").addEventListener("change", function (e) { setPlace(e.target.value); });
    document.querySelector(".sampler").addEventListener("click", function (e) {
      var b = e.target.closest("button[data-sample]");
      if (b) { setSample(b.getAttribute("data-sample")); var nb = document.querySelector('.sampler button[data-sample="' + b.getAttribute("data-sample") + '"]'); if (nb) { nb.focus(); } }
    });
    $("q").addEventListener("input", function (e) { S.query = e.target.value.trim(); renderGroups(); });
    $("q").addEventListener("keydown", function (e) {
      if (e.key === "Enter") {
        var hit = D.places.filter(function (p) { return matches(p, S.query); })[0];
        if (hit) { setPlace(hit.id, { focus: true }); }
      }
    });
    $("limits-details").addEventListener("toggle", function () {
      if ($("limits-details").open && !D.smoothReady) { loadSmooth().catch(showError); }
    });
    window.addEventListener("popstate", fromUrl);
    var t = null, lastW = $("hero-chart").clientWidth + "/" + $("place-panel").clientWidth;
    window.addEventListener("resize", function () {
      clearTimeout(t);
      t = setTimeout(function () {
        var w = $("hero-chart").clientWidth + "/" + $("place-panel").clientWidth;
        if (w !== lastW) {
          lastW = w; renderMap(); renderRepro(); renderHeroChart();
          if (placeLoaded(S.place)) { var pos = window.scrollY; renderPanel(); window.scrollTo(0, pos); }
        }
      }, 150);
    });
  }

  load().then(function () {
    renderLimits(); renderWitness(); renderSampler(); renderStatus(); renderPlaceSelect(); renderRepro();
    initOverview(); bind();
    return fromUrl();
  }).catch(showError);
})();
