/* Own SVG line charts, drawn like a chart recorder. No libraries. */
(function () {
  "use strict";

  function esc(s) {
    return String(s).replace(/[&<>"]/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c];
    });
  }

  function niceTicks(lo, hi, target) {
    if (!(hi > lo)) { hi = lo + 1; }
    var span = hi - lo, raw = span / (target || 5);
    var mag = Math.pow(10, Math.floor(Math.log10(raw)));
    var norm = raw / mag;
    var step = (norm < 1.5 ? 1 : norm < 3 ? 2 : norm < 7 ? 5 : 10) * mag;
    var start = Math.floor(lo / step) * step, end = Math.ceil(hi / step) * step;
    var out = [];
    for (var v = start; v <= end + step * 1e-6; v += step) { out.push(Math.round(v / step) * step); }
    return out;
  }

  /* opts: width, height, xDomain, yDomain (optional), xTicks [{v,l1,l2}], series
     [{cls, pts:[[x,y|null]], markers}], marks [{x,label}], yUnit */
  function lineChart(o) {
    var W = Math.max(280, Math.round(o.width)), H = o.height || 280;
    var m = { l: 40, r: 12, t: o.yUnit ? 20 : 10, b: o.twoLine ? 44 : 30 };
    var pw = W - m.l - m.r, ph = H - m.t - m.b;
    var ymin = Infinity, ymax = -Infinity;
    o.series.forEach(function (s) {
      s.pts.forEach(function (p) { if (p[1] !== null && isFinite(p[1])) { ymin = Math.min(ymin, p[1]); ymax = Math.max(ymax, p[1]); } });
    });
    if (o.yZero) { ymin = Math.min(0, ymin); }
    if (!isFinite(ymin)) { ymin = 0; ymax = 1; }
    var yt = niceTicks(ymin, ymax, Math.max(3, Math.round(ph / 48)));
    var y0 = yt[0], y1 = yt[yt.length - 1];
    var x0 = o.xDomain[0], x1 = o.xDomain[1];
    function X(v) { return m.l + (v - x0) / (x1 - x0) * pw; }
    function Y(v) { return m.t + (1 - (v - y0) / (y1 - y0)) * ph; }
    var g = "";
    (o.bands || []).forEach(function (bd) {
      var xa = X(bd.x0), xb = X(bd.x1);
      g += '<rect class="band ' + bd.cls + '" x="' + xa.toFixed(1) + '" y="' + m.t + '" width="' + Math.max(0, xb - xa).toFixed(1) + '" height="' + ph + '"/>';
    });
    yt.forEach(function (v) {
      var y = Y(v).toFixed(1);
      g += '<line class="gr" x1="' + m.l + '" x2="' + (W - m.r) + '" y1="' + y + '" y2="' + y + '"/>';
      g += '<text x="' + (m.l - 6) + '" y="' + (+y + 4) + '" text-anchor="end">' + esc(v % 1 ? v.toFixed(1) : v) + '</text>';
    });
    o.xTicks.forEach(function (t) {
      var x = X(t.v).toFixed(1);
      g += '<line class="gr" x1="' + x + '" x2="' + x + '" y1="' + m.t + '" y2="' + (m.t + ph) + '"/>';
      g += '<text x="' + x + '" y="' + (m.t + ph + 15) + '" text-anchor="middle">' + esc(t.l1) + '</text>';
      if (t.l2) { g += '<text x="' + x + '" y="' + (m.t + ph + 28) + '" text-anchor="middle">' + esc(t.l2) + '</text>'; }
    });
    if (o.yUnit) { g += '<text x="' + (m.l - 6) + '" y="10" text-anchor="end">' + esc(o.yUnit) + '</text>'; }
    g += '<path class="ax" d="M' + m.l + ' ' + m.t + 'V' + (m.t + ph) + 'H' + (W - m.r) + '"/>';
    (o.bands || []).forEach(function (bd) {
      if (bd.label) { g += '<text class="band-t" x="' + (X(bd.x0) + 4).toFixed(1) + '" y="' + (m.t + ph - 6) + '">' + esc(bd.label) + '</text>'; }
    });
    (o.marks || []).forEach(function (mk) {
      var x = X(mk.x).toFixed(1);
      g += '<line class="mark" x1="' + x + '" x2="' + x + '" y1="' + m.t + '" y2="' + (m.t + ph) + '"/>';
      var flip = +x - m.l < 80;
      if (mk.label) { g += '<text class="mark-t" x="' + (flip ? +x + 4 : +x - 4) + '" y="' + (m.t + 11) + '" text-anchor="' + (flip ? "start" : "end") + '">' + esc(mk.label) + '</text>'; }
    });
    o.series.forEach(function (s) {
      var d = "", pen = false;
      s.pts.forEach(function (p) {
        if (p[1] === null || !isFinite(p[1])) { pen = false; return; }
        d += (pen ? "L" : "M") + X(p[0]).toFixed(1) + " " + Y(p[1]).toFixed(1);
        pen = true;
      });
      if (!s.noline) { g += '<path class="s-' + s.cls + '" d="' + d + '"/>'; }
      if (s.markers) {
        s.pts.forEach(function (p) {
          if (p[1] !== null && isFinite(p[1])) { g += '<circle class="m-' + s.cls + '" cx="' + X(p[0]).toFixed(1) + '" cy="' + Y(p[1]).toFixed(1) + '" r="3.5"/>'; }
        });
      }
    });
    var label = o.label ? ' role="img" aria-label="' + esc(o.label) + '"' : "";
    var extra = o.attrs || "";
    var svg = '<svg viewBox="0 0 ' + W + " " + H + '" width="' + W + '" height="' + H + '"' + label + extra + ">" + g + '<g class="cursor-layer"></g></svg>';
    return { svg: svg, X: X, Y: Y, m: m, W: W, H: H, ph: ph, pw: pw, x0: x0, x1: x1 };
  }

  function legend(items) {
    return '<ul class="legend">' + items.map(function (it) {
      var shape = it.cls === "ifs"
        ? '<line x1="0" x2="28" y1="4" y2="4" class="s-ifs"/>'
        : it.cls === "obs" ? '<line x1="0" x2="28" y1="4" y2="4" class="s-obs"/>' : '<line x1="0" x2="28" y1="4" y2="4" class="s-zeus"/>';
      return '<li><svg class="chart" viewBox="0 0 28 8" aria-hidden="true">' + shape + "</svg><span>" + esc(it.text) + "</span></li>";
    }).join("") + "</ul>";
  }

  window.Charts = { lineChart: lineChart, legend: legend, niceTicks: niceTicks, esc: esc };
})();
