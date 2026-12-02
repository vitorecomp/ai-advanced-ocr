(function () {
  "use strict";

  var SVG_NS = "http://www.w3.org/2000/svg";

  function clearNode(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function svgEl(tag, attrs) {
    var el = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        el.setAttribute(key, String(attrs[key]));
      });
    }
    return el;
  }

  function showDetail(detailEl, pt, tierLabel) {
    if (!detailEl) {
      return;
    }
    clearNode(detailEl);
    var title = document.createElement("strong");
    title.textContent = pt.name + " (v" + pt.version + ")";
    detailEl.appendChild(title);

    var info = document.createElement("span");
    info.textContent =
      " — Shape: " +
      pt.shape +
      " | Speed: " +
      pt.pps.toFixed(2) +
      " p/s | " +
      tierLabel +
      ": $" +
      pt.cost.toFixed(4) +
      " / 1k pages | Accuracy: " +
      pt.accuracy.toFixed(2);
    detailEl.appendChild(info);
  }

  function computeBounds(valid) {
    var costs = valid.map(function (p) { return p.cost; });
    var accs = valid.map(function (p) { return p.accuracy; });
    var minX = Math.min.apply(null, costs);
    var maxX = Math.max.apply(null, costs);
    var minY = Math.min.apply(null, accs);
    var maxY = Math.max.apply(null, accs);

    var spanX = maxX - minX;
    var padX = spanX > 0 ? spanX * 0.12 : Math.max(0.05, maxX * 0.25 || 0.1);
    minX = Math.max(0, minX - padX);
    maxX = maxX + padX;

    var spanY = maxY - minY;
    var padY = spanY > 0 ? spanY * 0.12 : 5;
    minY = Math.max(0, minY - padY);
    maxY = Math.min(100, maxY + padY);
    if (maxY <= minY) {
      maxY = minY + 10;
    }
    return { minX: minX, maxX: maxX, minY: minY, maxY: maxY };
  }

  function drawAxes(svg, dims, bounds, tierLabel) {
    var i;
    for (i = 0; i <= 4; i += 1) {
      var frac = i / 4;
      var yVal = bounds.minY + frac * (bounds.maxY - bounds.minY);
      var yPos = dims.sy(yVal);
      svg.appendChild(
        svgEl("line", { x1: dims.padL, y1: yPos, x2: dims.width - dims.padR, y2: yPos, class: "chart-grid" })
      );
      var yTick = svgEl("text", { x: dims.padL - 8, y: yPos + 4, "text-anchor": "end", class: "chart-label" });
      yTick.textContent = yVal.toFixed(1);
      svg.appendChild(yTick);

      var xVal = bounds.minX + frac * (bounds.maxX - bounds.minX);
      var xPos = dims.sx(xVal);
      svg.appendChild(
        svgEl("line", { x1: xPos, y1: dims.padT, x2: xPos, y2: dims.height - dims.padB, class: "chart-grid" })
      );
      var xTick = svgEl("text", { x: xPos, y: dims.height - dims.padB + 18, "text-anchor": "middle", class: "chart-label" });
      xTick.textContent = "$" + xVal.toFixed(3);
      svg.appendChild(xTick);
    }

    svg.appendChild(svgEl("line", { x1: dims.padL, y1: dims.padT, x2: dims.padL, y2: dims.height - dims.padB, class: "chart-axis" }));
    svg.appendChild(svgEl("line", { x1: dims.padL, y1: dims.height - dims.padB, x2: dims.width - dims.padR, y2: dims.height - dims.padB, class: "chart-axis" }));

    var xTitle = svgEl("text", { x: dims.padL + dims.plotW / 2, y: dims.height - 8, "text-anchor": "middle", class: "chart-label" });
    xTitle.textContent = "Cost per 1,000 pages USD (" + tierLabel + ")";
    svg.appendChild(xTitle);

    var yTitle = svgEl("text", {
      x: 16,
      y: dims.padT + dims.plotH / 2,
      "text-anchor": "middle",
      transform: "rotate(-90 16 " + (dims.padT + dims.plotH / 2) + ")",
      class: "chart-label"
    });
    yTitle.textContent = "Accuracy";
    svg.appendChild(yTitle);
  }

  function buildPointNode(pt, cx, cy, pointNodes, detailEl, tierLabel) {
    var g = svgEl("g", {
      class: "chart-point",
      tabindex: "0",
      role: "button",
      "aria-label":
        pt.name + " v" + pt.version + ", " + pt.shape + ", cost $" + pt.cost.toFixed(4) + ", accuracy " + pt.accuracy.toFixed(2)
    });
    g.appendChild(svgEl("circle", { cx: cx, cy: cy, r: 6 }));
    var lbl = svgEl("text", { x: cx + 9, y: cy + 4, class: "chart-point-label" });
    lbl.textContent = pt.name;
    g.appendChild(lbl);

    function activate() {
      pointNodes.forEach(function (n) { n.classList.remove("is-selected"); });
      g.classList.add("is-selected");
      showDetail(detailEl, pt, tierLabel);
    }

    g.addEventListener("mouseenter", activate);
    g.addEventListener("focus", activate);
    g.addEventListener("click", activate);
    g.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        activate();
      }
    });
    return g;
  }

  function renderCostAccuracyChart(container, detailEl, points, tierLabel) {
    if (!container) {
      return;
    }
    clearNode(container);

    var valid = points.filter(function (pt) {
      return typeof pt.cost === "number" && isFinite(pt.cost) && typeof pt.accuracy === "number" && isFinite(pt.accuracy);
    });
    if (valid.length === 0) {
      var msg = document.createElement("p");
      msg.className = "muted";
      msg.textContent = "No models match both speed pricing (" + tierLabel + ") and accuracy for the active filters.";
      container.appendChild(msg);
      return;
    }

    var bounds = computeBounds(valid);
    var width = 760;
    var height = 340;
    var padL = 64;
    var padR = 32;
    var padT = 24;
    var padB = 48;
    var plotW = width - padL - padR;
    var plotH = height - padT - padB;
    var dims = {
      width: width,
      height: height,
      padL: padL,
      padR: padR,
      padT: padT,
      padB: padB,
      plotW: plotW,
      plotH: plotH,
      sx: function (val) { return padL + ((val - bounds.minX) / (bounds.maxX - bounds.minX || 1)) * plotW; },
      sy: function (val) { return padT + plotH - ((val - bounds.minY) / (bounds.maxY - bounds.minY || 1)) * plotH; }
    };

    var svg = svgEl("svg", {
      viewBox: "0 0 " + width + " " + height,
      class: "chart-svg",
      role: "img",
      "aria-label": "Cost per 1,000 pages vs accuracy scatter chart"
    });
    drawAxes(svg, dims, bounds, tierLabel);

    var pointNodes = [];
    valid.forEach(function (pt) {
      var node = buildPointNode(pt, dims.sx(pt.cost), dims.sy(pt.accuracy), pointNodes, detailEl, tierLabel);
      pointNodes.push(node);
      svg.appendChild(node);
    });
    container.appendChild(svg);
  }

  window.OCRBenchChart = { renderCostAccuracyChart: renderCostAccuracyChart };
})();
