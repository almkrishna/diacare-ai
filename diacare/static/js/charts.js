// Draws the charts described by <figure class="chart" data-chart='{...}'>.
// Hand-written so the app needs no chart library and works offline.
// Every figure also carries its data as an HTML table, so nothing here is the only way to read a value.
(function () {
  "use strict";

  var NS = "http://www.w3.org/2000/svg";
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  function svgEl(name, attrs, parent) {
    var node = document.createElementNS(NS, name);
    for (var key in attrs) { node.setAttribute(key, attrs[key]); }
    if (parent) { parent.appendChild(node); }
    return node;
  }
  function htmlEl(tag, className, text, parent) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== null && text !== undefined) { node.textContent = text; }   // labels are data: never innerHTML
    if (parent) { parent.appendChild(node); }
    return node;
  }
  function fmt(value, digits) {
    if (value === null || value === undefined) { return "–"; }
    var s = Number(value).toFixed(digits === undefined ? 1 : digits);
    return s.indexOf(".") >= 0 ? s.replace(/0+$/, "").replace(/\.$/, "") : s;
  }
  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function parseX(value, kind) {
    if (kind === "number") { return Number(value); }
    var m = /^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?/.exec(value);
    return Date.UTC(+m[1], +m[2] - 1, +m[3], m[4] ? +m[4] : 0, m[5] ? +m[5] : 0);
  }
  function formatX(x, kind, style) {
    if (kind === "number") { return fmt(x, 2); }
    var d = new Date(x);
    var day = d.getUTCDate() + " " + MONTHS[d.getUTCMonth()];
    var time = pad(d.getUTCHours()) + ":" + pad(d.getUTCMinutes());
    if (kind === "datetime") { return style === "time" ? time : style === "day" ? day : day + ", " + time; }
    return style === "full" ? day + " " + d.getUTCFullYear() : day;
  }
  function niceTicks(min, max, count) {
    var span = max - min || 1;
    var raw = span / Math.max(1, count);
    var pow = Math.pow(10, Math.floor(Math.log(raw) / Math.LN10));
    var step = [1, 2, 2.5, 5, 10].map(function (m) { return m * pow; }).filter(function (s) { return s >= raw; })[0];
    var ticks = [];
    for (var v = Math.ceil(min / step - 1e-9) * step; v <= max + step * 1e-9; v += step) {
      ticks.push(Math.round(v / step) * step);
    }
    return { ticks: ticks, step: step };
  }

  // Tick positions for a time axis: whole hours for a short trace, whole days otherwise.
  // Dates start at the first value (so weekly entries get weekly ticks); date-times snap to the clock.
  function timeTicks(xmin, xmax, want, kind) {
    var HOUR = 3600e3, DAY = 24 * HOUR;
    var span = xmax - xmin;
    if (span <= 0) { return [xmin]; }
    var hourly = kind === "datetime" && span <= 36 * HOUR;
    var steps = hourly ? [HOUR, 2 * HOUR, 3 * HOUR, 4 * HOUR, 6 * HOUR, 12 * HOUR]
                       : [DAY, 2 * DAY, 3 * DAY, 7 * DAY, 14 * DAY, 30 * DAY, 60 * DAY, 90 * DAY, 180 * DAY, 365 * DAY];
    var step = steps[steps.length - 1];
    for (var i = 0; i < steps.length; i++) { if (span / steps[i] <= want) { step = steps[i]; break; } }
    var ticks = [];
    for (var t = kind === "datetime" ? Math.ceil(xmin / step) * step : xmin; t <= xmax + 1; t += step) { ticks.push(t); }
    return ticks;
  }

  // ---------------------------------------------------------------- tooltip (one for the whole page)
  var tip = null;
  function showTip(title, rows, clientX, clientY) {
    if (!tip) {
      tip = htmlEl("div", "chart-tip", null, document.body);
      tip.setAttribute("aria-hidden", "true");
    }
    tip.textContent = "";
    if (title) { htmlEl("div", "chart-tip-title", title, tip); }
    rows.forEach(function (r) {
      var row = htmlEl("div", "chart-tip-row", null, tip);
      if (r.key) { htmlEl("span", "key " + r.key, null, row); }
      htmlEl("strong", null, r.value, row);            // the value leads
      if (r.name) { htmlEl("span", "name", r.name, row); }
    });
    tip.hidden = false;
    var w = tip.offsetWidth, h = tip.offsetHeight;
    var x = clientX + 14, y = clientY - h - 12;
    if (x + w > window.innerWidth - 8) { x = clientX - w - 14; }
    if (x < 8) { x = 8; }
    if (y < 8) { y = clientY + 18; }
    tip.style.left = x + "px";
    tip.style.top = y + "px";
  }
  function hideTip() { if (tip) { tip.hidden = true; } }
  function bindTip(node, title, rows) {
    node.addEventListener("pointermove", function (e) { showTip(title, rows, e.clientX, e.clientY); });
    node.addEventListener("pointerleave", hideTip);
    node.addEventListener("focus", function () {
      var box = node.getBoundingClientRect();
      showTip(title, rows, box.left + box.width / 2, box.top);
    });
    node.addEventListener("blur", hideTip);
  }

  // ---------------------------------------------------------------- line and column charts
  function renderXY(fig, spec) {
    var plot = fig.querySelector(".chart-plot");
    var oldLegend = fig.querySelector(".chart-legend");
    if (oldLegend) { oldLegend.remove(); }
    plot.textContent = "";

    var isColumns = spec.type === "columns";
    var series = spec.series;
    var n = spec.x.length;
    var digits = spec.digits === undefined ? 1 : spec.digits;
    var unit = spec.unit ? " " + spec.unit : "";
    if (!n) { htmlEl("p", "muted small", "No data to plot yet.", plot); return; }

    if (series.length > 1) {
      var legend = htmlEl("ul", "chart-legend", null, null);
      series.forEach(function (s, i) {
        var li = htmlEl("li", null, null, legend);
        htmlEl("span", "key key-line " + (s.muted ? "muted" : "s" + (i + 1)), null, li);
        li.appendChild(document.createTextNode(s.name));
      });
      fig.insertBefore(legend, plot);
    }

    var W = Math.max(260, Math.floor(plot.clientWidth));
    var H = 240;
    var m = { l: 46, r: spec.endLabel ? 58 : 16, t: 14, b: 28 };
    var iw = W - m.l - m.r, ih = H - m.t - m.b;
    var svg = svgEl("svg", { viewBox: "0 0 " + W + " " + H, height: H, role: "img", tabindex: "0",
                            "aria-label": (fig.querySelector(".chart-title") || {}).textContent +
                              ". Use the left and right arrow keys to read values." }, plot);

    // y scale
    var all = [];
    series.forEach(function (s) { s.values.forEach(function (v) { if (v !== null && v !== undefined) { all.push(v); } }); });
    (spec.refLines || []).forEach(function (r) { all.push(r.value); });
    if (!all.length) { all = [0, 1]; }
    var lo = Math.min.apply(null, all), hi = Math.max.apply(null, all);
    if (isColumns) { lo = 0; hi = hi || 1; }
    else if (hi === lo) { lo -= 1; hi += 1; }
    else { var padY = (hi - lo) * 0.08; lo -= padY; hi += padY; }
    var fixedLo = !isColumns && spec.yMin !== null && spec.yMin !== undefined;
    var fixedHi = spec.yMax !== null && spec.yMax !== undefined;
    if (fixedLo) { lo = Math.min(spec.yMin, Math.min.apply(null, all)); }
    if (fixedHi) { hi = Math.max(spec.yMax, Math.max.apply(null, all)); }
    // End the axis on round numbers, then place a tick on each step.
    var yStep = niceTicks(lo, hi, 4).step;
    if (!fixedLo && !isColumns) { lo = Math.floor(lo / yStep + 1e-9) * yStep; }
    if (!fixedHi) { hi = Math.ceil(hi / yStep - 1e-9) * yStep; }
    var yt = { ticks: [], step: yStep };
    for (var tv0 = Math.ceil(lo / yStep - 1e-9) * yStep; tv0 <= hi + yStep * 1e-9; tv0 += yStep) {
      yt.ticks.push(Math.round(tv0 / yStep) * yStep);
    }
    function sy(v) { return m.t + ih - (v - lo) / (hi - lo) * ih; }

    // x scale
    var xs = spec.x.map(function (v) { return parseX(v, spec.xKind); });
    var xmin = Math.min.apply(null, xs), xmax = Math.max.apply(null, xs);
    var band = iw / n;
    function sx(i) {
      if (isColumns) { return m.l + band * (i + 0.5); }
      return xmax === xmin ? m.l + iw / 2 : m.l + (xs[i] - xmin) / (xmax - xmin) * iw;
    }
    var px = xs.map(function (_, i) { return sx(i); });

    // grid, axis and tick labels
    yt.ticks.forEach(function (t) {
      if (t < lo - 1e-9 || t > hi + 1e-9) { return; }
      svgEl("line", { class: "grid-line", x1: m.l, x2: W - m.r, y1: sy(t), y2: sy(t) }, svg);
      svgEl("text", { class: "tick", x: m.l - 8, y: sy(t) + 4, "text-anchor": "end" }, svg).textContent =
        fmt(t, yt.step < 1 ? 2 : yt.step % 1 ? 1 : 0);
    });
    svgEl("line", { class: "axis-line", x1: m.l, x2: W - m.r, y1: m.t + ih, y2: m.t + ih }, svg);

    var span = xmax - xmin;
    var tickStyle = spec.xKind === "datetime" ? (span <= 36 * 3600e3 ? "time" : "day") : "short";
    var want = Math.max(2, Math.min(7, Math.floor(iw / 84)));
    var used = {};
    function xLabel(xPos, text, anchor) {
      if (used[text]) { return; }
      used[text] = true;
      svgEl("text", { class: "tick", x: xPos, y: H - 8, "text-anchor": anchor || "middle" }, svg).textContent = text;
    }
    if (isColumns) {
      var every = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(iw / 58))));
      for (var c = n - 1; c >= 0; c -= every) { xLabel(px[c], formatX(xs[c], spec.xKind, "short")); }
    } else if (spec.xKind === "number") {
      niceTicks(xmin, xmax, want).ticks.forEach(function (t) {
        xLabel(m.l + (t - xmin) / (xmax - xmin || 1) * iw, fmt(t, 2));
      });
    } else {
      timeTicks(xmin, xmax, want, spec.xKind).forEach(function (tv) {
        var tx = span > 0 ? m.l + (tv - xmin) / span * iw : m.l + iw / 2;
        // a label at either end of the axis grows inwards, so it cannot leave the plot
        var anchor = span > 0 && tx - m.l < 18 ? "start" : span > 0 && !spec.endLabel && W - m.r - tx < 18 ? "end" : "middle";
        xLabel(tx, formatX(tv, spec.xKind, tickStyle), anchor);
      });
    }

    // marks. Where each one is drawn is remembered, so that a reference-line label is never put on top of data.
    var bars = [];
    var obstacles = [];
    series.forEach(function (s, si) {
      var cls = s.muted ? "muted" : "s" + (si + 1);
      if (isColumns) {
        var bw = Math.max(2, Math.min(24, band - 2));
        s.values.forEach(function (v, i) {
          if (v === null || v === undefined || v <= 0) { bars.push(null); return; }
          var top = sy(v), base = sy(0), x0 = px[i] - bw / 2, r = Math.min(4, bw / 2, base - top);
          obstacles.push({ x0: x0, x1: x0 + bw, y0: top, y1: base });
          var d = "M" + x0 + "," + base + "V" + (top + r) + "Q" + x0 + "," + top + " " + (x0 + r) + "," + top +
                  "H" + (x0 + bw - r) + "Q" + (x0 + bw) + "," + top + " " + (x0 + bw) + "," + (top + r) + "V" + base + "Z";
          bars.push(svgEl("path", { class: "bar " + cls, d: d }, svg));
        });
        return;
      }
      var d = "", pen = false, first = null, last = null;
      s.values.forEach(function (v, i) {
        if (v === null || v === undefined) { pen = false; return; }
        d += (pen ? "L" : "M") + px[i].toFixed(1) + "," + sy(v).toFixed(1);
        if (pen) {
          var y0 = sy(s.values[last]), y1 = sy(v);
          obstacles.push({ x0: px[last], x1: px[i], y0: Math.min(y0, y1), y1: Math.max(y0, y1) });
        }
        pen = true;
        if (first === null) { first = i; }
        last = i;
      });
      if (spec.area && series.length === 1 && first !== null) {
        svgEl("path", { class: "area " + cls, d: d + "L" + px[last] + "," + (m.t + ih) + "L" + px[first] + "," + (m.t + ih) + "Z" }, svg);
      }
      svgEl("path", { class: "line " + cls, d: d }, svg);
      if (!s.muted && n <= 31) {
        s.values.forEach(function (v, i) {
          if (v !== null && v !== undefined) { svgEl("circle", { class: "dot " + cls, cx: px[i], cy: sy(v), r: 4 }, svg); }
        });
      }
      if (spec.endLabel && si === 0 && last !== null) {
        svgEl("text", { class: "end-label", x: px[last] + 9, y: sy(s.values[last]) + 4 }, svg).textContent = fmt(s.values[last], digits);
      }
    });

    // reference lines: dashed, named, across the full width and above the marks.
    // The name sits on a plate of the card colour so that no grid line runs through the text. The plate must
    // never cover data, so the name goes to the first of four spots (right or left end, above or below the
    // line) where no mark is drawn. If every spot is taken it is written without a plate.
    function onData(box) {
      return obstacles.some(function (o) {
        return o.x1 >= box.x - 5 && o.x0 <= box.x + box.width + 5 && o.y1 >= box.y - 2 && o.y0 <= box.y + box.height + 2;
      });
    }
    (spec.refLines || []).forEach(function (r) {
      var y = sy(r.value);
      svgEl("line", { class: "ref-line", x1: m.l, x2: W - m.r, y1: y, y2: y }, svg);
      var plate = svgEl("rect", { class: "ref-plate", rx: 3 }, svg);
      var label = svgEl("text", { class: "ref-label" }, svg);
      label.textContent = r.label;
      var spots = [["end", W - m.r - 6, y - 7], ["end", W - m.r - 6, y + 16], ["start", m.l + 6, y - 7], ["start", m.l + 6, y + 16]];
      var box = null, clear = false;
      function place(spot) {
        label.setAttribute("text-anchor", spot[0]); label.setAttribute("x", spot[1]); label.setAttribute("y", spot[2]);
        return label.getBBox ? label.getBBox() : null;
      }
      for (var k = 0; k < spots.length && !clear; k++) {
        box = place(spots[k]);
        if (!box || !box.width) { break; }                                     // cannot measure: keep the first spot
        clear = box.y >= m.t - 2 && box.y + box.height <= m.t + ih && !onData(box);
      }
      if (!clear) { box = place(spots[0]); }
      if (clear && box && box.width) {
        plate.setAttribute("x", box.x - 4); plate.setAttribute("y", box.y - 1);
        plate.setAttribute("width", box.width + 8); plate.setAttribute("height", box.height + 2);
      } else {
        plate.remove();
      }
    });

    // hover and keyboard: the pointer only has to be nearest to a position, never on a mark
    var cross = svgEl("line", { class: "crosshair", y1: m.t, y2: m.t + ih, visibility: "hidden" }, svg);
    var markers = isColumns ? [] : series.map(function (s, si) {
      return svgEl("circle", { class: "dot " + (s.muted ? "muted" : "s" + (si + 1)), r: 5, visibility: "hidden" }, svg);
    });
    var current = -1;
    function nearest(clientX) {
      var box = svg.getBoundingClientRect();
      var x = (clientX - box.left) * (W / box.width), best = 0, bestD = Infinity;
      for (var i = 0; i < n; i++) { var dist = Math.abs(px[i] - x); if (dist < bestD) { bestD = dist; best = i; } }
      return best;
    }
    function activate(i, clientX, clientY) {
      current = i;
      if (isColumns) {
        bars.forEach(function (b, j) { if (b) { b.classList.toggle("is-dim", j !== i); } });
      } else {
        cross.setAttribute("x1", px[i]); cross.setAttribute("x2", px[i]); cross.setAttribute("visibility", "visible");
        series.forEach(function (s, si) {
          var v = s.values[i];
          if (v === null || v === undefined || s.muted) { markers[si].setAttribute("visibility", "hidden"); return; }
          markers[si].setAttribute("cx", px[i]); markers[si].setAttribute("cy", sy(v)); markers[si].setAttribute("visibility", "visible");
        });
      }
      var rows = series.map(function (s, si) {
        var v = s.values[i];
        return { key: series.length > 1 ? "key-line " + (s.muted ? "muted" : "s" + (si + 1)) : "",
                 value: v === null || v === undefined ? "no entry" : fmt(v, digits) + unit, name: s.name };
      });
      if (clientX === undefined) {
        var box = svg.getBoundingClientRect();
        clientX = box.left + px[i] * box.width / W;
        clientY = box.top + m.t;
      }
      showTip(formatX(xs[i], spec.xKind, "full"), rows, clientX, clientY);
    }
    function deactivate() {
      current = -1;
      cross.setAttribute("visibility", "hidden");
      markers.forEach(function (mk) { mk.setAttribute("visibility", "hidden"); });
      bars.forEach(function (b) { if (b) { b.classList.remove("is-dim"); } });
      hideTip();
    }
    function onPointer(e) { activate(nearest(e.clientX), e.clientX, e.clientY); }
    svg.addEventListener("pointermove", onPointer);
    svg.addEventListener("pointerdown", onPointer);
    svg.addEventListener("pointerleave", deactivate);
    svg.addEventListener("blur", deactivate);
    svg.addEventListener("focus", function () { if (current < 0) { activate(n - 1); } });
    svg.addEventListener("keydown", function (e) {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") { return; }
      e.preventDefault();
      var next = current < 0 ? n - 1 : current + (e.key === "ArrowRight" ? 1 : -1);
      activate(Math.max(0, Math.min(n - 1, next)));
    });
  }

  // ---------------------------------------------------------------- ranked horizontal bars
  function renderBars(fig, spec) {
    var plot = fig.querySelector(".chart-plot");
    plot.textContent = "";
    var max = spec.max || Math.max.apply(null, spec.items.map(function (i) { return i.value; })) || 1;
    var emphasis = spec.items.some(function (i) { return i.emphasis; });
    var list = htmlEl("div", "hbars" + (emphasis ? " has-emphasis" : ""), null, plot);
    spec.items.forEach(function (item) {
      var row = htmlEl("div", "hbar" + (item.emphasis ? " is-emphasis" : ""), null, list);
      var value = fmt(item.value, spec.digits) + (spec.unit ? " " + spec.unit : "");
      htmlEl("div", "hbar-label", item.label, row);
      var fill = htmlEl("div", "hbar-fill", null, htmlEl("div", "hbar-track", null, row));
      fill.style.width = Math.max(0, Math.min(100, 100 * item.value / max)) + "%";
      htmlEl("div", "hbar-value", value, row);
      row.tabIndex = 0;
      row.setAttribute("role", "img");
      row.setAttribute("aria-label", item.label + ": " + value + (item.note ? ", " + item.note : ""));
      var rows = [{ value: value, name: spec.name }];
      if (item.note) { rows.push({ value: "", name: item.note }); }
      bindTip(row, item.label, rows);
    });
  }

  // ---------------------------------------------------------------- bars either side of a centre line
  function renderDiverging(fig, spec) {
    var plot = fig.querySelector(".chart-plot");
    plot.textContent = "";
    var legend = htmlEl("div", "div-legend", null, plot);
    htmlEl("span", null, "", legend);
    var sides = htmlEl("div", null, null, legend);
    var left = htmlEl("span", null, null, sides);
    htmlEl("span", "key key-box neg", null, left);
    left.appendChild(document.createTextNode(spec.negative));
    var right = htmlEl("span", null, null, sides);
    right.appendChild(document.createTextNode(spec.positive));
    htmlEl("span", "key key-box pos", null, right);
    htmlEl("i", null, "", legend);

    var maxAbs = Math.max.apply(null, spec.items.map(function (i) { return Math.abs(i.value); })) || 1;
    var list = htmlEl("div", "hbars diverging", null, plot);
    spec.items.forEach(function (item) {
      var positive = item.value >= 0;
      var row = htmlEl("div", "hbar " + (positive ? "is-pos" : "is-neg"), null, list);
      var label = htmlEl("div", "hbar-label", item.label, row);
      if (item.note) { htmlEl("small", null, item.note, label); }
      var fill = htmlEl("div", "hbar-fill", null, htmlEl("div", "hbar-track", null, row));
      var half = 50 * Math.abs(item.value) / maxAbs;
      fill.style.left = (positive ? 50 : 50 - half) + "%";
      fill.style.width = half + "%";
      var value = (item.value > 0 ? "+" : "") + Number(item.value).toFixed(spec.digits);
      htmlEl("div", "hbar-value", value, row);
      var direction = item.value > 0 ? spec.positive : item.value < 0 ? spec.negative : "No effect";
      row.tabIndex = 0;
      row.setAttribute("role", "img");
      row.setAttribute("aria-label", item.label + (item.note ? " (" + item.note + ")" : "") + ": " + value + ", " + direction);
      bindTip(row, item.label, [{ value: value, name: direction }].concat(item.note ? [{ value: "", name: item.note }] : []));
    });
  }

  // ---------------------------------------------------------------- one whole split into parts
  function renderSegments(fig, spec) {
    var plot = fig.querySelector(".chart-plot");
    plot.textContent = "";
    var bar = htmlEl("div", "segbar", null, plot);
    var legend = htmlEl("ul", "chart-legend seg-legend", null, plot);
    var unit = spec.unit === "%" ? "\u00a0%" : spec.unit || "";
    spec.parts.forEach(function (part) {
      var value = fmt(part.value, spec.digits) + unit;
      var li = htmlEl("li", null, null, legend);
      htmlEl("span", "key key-box st-" + part.status, null, li);
      li.appendChild(document.createTextNode(part.label));
      htmlEl("strong", null, value, li);
      if (part.value <= 0) { return; }
      var seg = htmlEl("div", "seg st-" + part.status, null, bar);
      seg.style.flexGrow = part.value;
      seg.style.flexBasis = "0";
      var inside = htmlEl("span", null, value, seg);
      seg.tabIndex = 0;
      seg.setAttribute("role", "img");
      seg.setAttribute("aria-label", part.label + ": " + value);
      bindTip(seg, part.label, [{ value: value, name: "of readings" }]);
      // Print the share inside the block only where it fits; the legend carries it in every case.
      inside.hidden = inside.offsetWidth + 14 > seg.clientWidth;
    });
  }

  var RENDERERS = { line: renderXY, columns: renderXY, bars: renderBars, diverging: renderDiverging, segments: renderSegments };

  function draw(fig) {
    var spec;
    try { spec = JSON.parse(fig.getAttribute("data-chart")); } catch (e) { return; }
    var render = RENDERERS[spec.type];
    if (render) { render(fig, spec); }
  }

  var figures = document.querySelectorAll("figure.chart[data-chart]");
  figures.forEach(draw);
  if (window.ResizeObserver) {
    var widths = new WeakMap(), pending = null;
    var observer = new ResizeObserver(function (entries) {
      entries.forEach(function (entry) {
        var fig = entry.target.closest("figure.chart");
        var w = Math.round(entry.contentRect.width);
        if (widths.get(fig) === w) { return; }
        var firstTime = !widths.has(fig);
        widths.set(fig, w);
        if (firstTime) { return; }
        window.cancelAnimationFrame(pending);
        pending = window.requestAnimationFrame(function () { hideTip(); draw(fig); });
      });
    });
    figures.forEach(function (fig) { observer.observe(fig.querySelector(".chart-plot")); });
  }
})();
