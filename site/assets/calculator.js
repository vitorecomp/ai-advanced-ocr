(function () {
  "use strict";

  function buildCalcRowEl(entry, numPages, tier, common) {
    var pps = entry.pages_per_second_median;
    var startup = typeof entry.startup_seconds === "number" ? entry.startup_seconds : 0;
    var hourly = (entry.hourly_usd || {})[tier];
    var hasPrice = typeof hourly === "number" && isFinite(hourly) && hourly >= 0;
    var hours = (startup + numPages / pps) / 3600;
    var jobCost = hasPrice ? hourly * hours : null;
    var c1k = hasPrice ? (hourly / (pps * 3600)) * 1000 : null;

    var tr = document.createElement("tr");
    tr.appendChild(common.makeModelLinkCell(entry.model, entry.model_name || entry.model));

    var tdShape = document.createElement("td");
    var code = document.createElement("code");
    code.textContent = entry.shape;
    tdShape.appendChild(code);
    tr.appendChild(tdShape);

    var cells = [
      common.fmtNum(pps, 2),
      common.fmtNum(startup, 1) + "s",
      common.fmtUsd(hourly, 4),
      common.fmtUsd(c1k, 4),
      common.fmtNum(hours, 3) + " h",
      common.fmtUsd(jobCost, 4)
    ];
    cells.forEach(function (txt) {
      var td = document.createElement("td");
      td.className = "num";
      td.textContent = txt;
      tr.appendChild(td);
    });
    return tr;
  }

  function initCalculator(data, common) {
    var tbody = document.getElementById("calc-tbody");
    var pagesEl = document.getElementById("calc-pages");
    var tierEl = document.getElementById("calc-tier");
    var shapeEl = document.getElementById("calc-shape");
    var statusEl = document.getElementById("calc-status");
    if (!tbody || !pagesEl || !tierEl) {
      return;
    }

    function update() {
      var rawN = parseInt(pagesEl.value, 10);
      var numPages = isFinite(rawN) && rawN >= 0 ? rawN : 0;
      var tier = tierEl.value || "on_demand";
      var shapeFilter = shapeEl ? shapeEl.value : "";

      var items = (data.speed_cost_matrix || []).filter(function (entry) {
        if (!entry || entry.status !== "finished" || entry.valid === false) {
          return false;
        }
        if (typeof entry.pages_per_second_median !== "number" || entry.pages_per_second_median <= 0) {
          return false;
        }
        return !shapeFilter || entry.shape === shapeFilter;
      });

      common.clearNode(tbody);
      if (items.length === 0) {
        var emptyTr = document.createElement("tr");
        var emptyTd = document.createElement("td");
        emptyTd.colSpan = 8;
        emptyTd.className = "empty-cell";
        emptyTd.textContent = "No matching valid speed measurements available.";
        emptyTr.appendChild(emptyTd);
        tbody.appendChild(emptyTr);
      } else {
        items.forEach(function (entry) {
          tbody.appendChild(buildCalcRowEl(entry, numPages, tier, common));
        });
      }

      if (statusEl) {
        statusEl.textContent =
          "Showing estimates for " +
          numPages.toLocaleString() +
          " pages at " +
          (common.TIER_LABELS[tier] || tier) +
          " prices.";
      }
    }

    pagesEl.addEventListener("input", update);
    tierEl.addEventListener("change", update);
    if (shapeEl) {
      shapeEl.addEventListener("change", update);
    }
    update();
  }

  document.addEventListener("DOMContentLoaded", function () {
    var common = window.OCRBenchCommon;
    var data = common && common.readEmbeddedData();
    if (data) {
      initCalculator(data, common);
    }
  });
})();
