(function () {
  "use strict";

  function buildSpeedLookup(matrix) {
    var map = {};
    (matrix || []).forEach(function (entry) {
      if (!entry || entry.status !== "finished" || entry.valid === false) {
        return;
      }
      if (!map[entry.model]) {
        map[entry.model] = [];
      }
      map[entry.model].push(entry);
    });
    return map;
  }

  function entryToOverview(entry, tier, acc, accDs) {
    var mc = entry.cost_per_1k_pages_usd || {};
    return {
      shape: entry.shape,
      pps: typeof entry.pages_per_second_median === "number" ? entry.pages_per_second_median : null,
      cost: typeof mc[tier] === "number" ? mc[tier] : null,
      cpuBound: Boolean(entry.cpu_bound),
      acc: acc,
      accDs: accDs
    };
  }

  function resolveOverviewEntry(model, speedByModel, tier, shapeFilter) {
    var head = model.headline || {};
    var acc = typeof head.accuracy_score === "number" ? head.accuracy_score : null;
    var accDs = head.accuracy_dataset || null;
    var candidates = speedByModel[model.id] || [];

    if (shapeFilter) {
      var matched = null;
      candidates.forEach(function (c) {
        if (c.shape === shapeFilter && !matched) {
          matched = c;
        }
      });
      if (matched) {
        return entryToOverview(matched, tier, acc, accDs);
      }
      if (head.shape === shapeFilter) {
        var hc = head.cost_per_1k_pages_usd || {};
        return {
          shape: head.shape,
          pps: typeof head.pages_per_second === "number" ? head.pages_per_second : null,
          cost: typeof hc[tier] === "number" ? hc[tier] : null,
          cpuBound: Boolean(head.cpu_bound),
          acc: acc,
          accDs: accDs
        };
      }
      return null;
    }

    var best = null;
    candidates.forEach(function (c) {
      var c1k = (c.cost_per_1k_pages_usd || {})[tier];
      if (typeof c1k === "number" && isFinite(c1k) && (!best || c1k < best.cost)) {
        best = entryToOverview(c, tier, acc, accDs);
      }
    });
    if (best) {
      return best;
    }
    var headCosts = head.cost_per_1k_pages_usd || {};
    return {
      shape: head.shape || "—",
      pps: typeof head.pages_per_second === "number" ? head.pages_per_second : null,
      cost: typeof headCosts[tier] === "number" ? headCosts[tier] : null,
      cpuBound: Boolean(head.cpu_bound),
      acc: acc,
      accDs: accDs
    };
  }

  function sortRows(rows, sortState) {
    rows.sort(function (a, b) {
      var dir = sortState.dir === "asc" ? 1 : -1;
      if (sortState.key === "model") {
        return String(a.model.name || a.model.id || "").localeCompare(String(b.model.name || b.model.id || "")) * dir;
      }
      if (sortState.key === "kind") {
        return String(a.model.kind || "").localeCompare(String(b.model.kind || "")) * dir;
      }
      if (sortState.key === "license") {
        return String(a.comm).localeCompare(String(b.comm)) * dir;
      }
      if (sortState.key === "shape") {
        return String(a.resolved.shape).localeCompare(String(b.resolved.shape)) * dir;
      }
      var va = sortState.key === "accuracy" ? a.resolved.acc : sortState.key === "speed" ? a.resolved.pps : a.resolved.cost;
      var vb = sortState.key === "accuracy" ? b.resolved.acc : sortState.key === "speed" ? b.resolved.pps : b.resolved.cost;
      if (va === null && vb === null) { return 0; }
      if (va === null) { return 1; }
      if (vb === null) { return -1; }
      return (va - vb) * dir;
    });
  }

  function buildOverviewRowEl(item, common) {
    var m = item.model;
    var r = item.resolved;
    var tr = document.createElement("tr");
    tr.appendChild(common.makeModelLinkCell(m.id, m.name || m.id));

    var tdKind = document.createElement("td");
    tdKind.textContent = common.KIND_LABELS[m.kind] || m.kind || "";
    tr.appendChild(tdKind);

    var tdLic = document.createElement("td");
    if (item.spdx) {
      tdLic.appendChild(document.createTextNode(item.spdx + " "));
    }
    var tone = item.comm === "yes" ? "ok" : item.comm === "restricted" ? "warn" : item.comm === "no" ? "danger" : "neutral";
    tdLic.appendChild(common.makeBadge("commercial: " + item.comm, tone));
    tr.appendChild(tdLic);

    var tdShape = document.createElement("td");
    var code = document.createElement("code");
    code.textContent = r.shape;
    tdShape.appendChild(code);
    if (r.cpuBound) {
      tdShape.appendChild(document.createTextNode(" "));
      tdShape.appendChild(common.makeBadge("CPU-bound", "warn"));
    }
    tr.appendChild(tdShape);

    var tdAcc = document.createElement("td");
    tdAcc.className = "num";
    tdAcc.textContent = common.fmtNum(r.acc, 2);
    if (r.accDs) {
      var dsSpan = document.createElement("span");
      dsSpan.className = "muted";
      dsSpan.textContent = " (" + r.accDs + ")";
      tdAcc.appendChild(dsSpan);
    }
    tr.appendChild(tdAcc);

    var tdSpd = document.createElement("td");
    tdSpd.className = "num";
    tdSpd.textContent = common.fmtNum(r.pps, 2);
    tr.appendChild(tdSpd);

    var tdCost = document.createElement("td");
    tdCost.className = "num";
    tdCost.textContent = common.fmtUsd(r.cost, 4);
    tr.appendChild(tdCost);
    return tr;
  }

  function renderEmptyRow(tbody, colSpan, message) {
    var emptyTr = document.createElement("tr");
    var emptyTd = document.createElement("td");
    emptyTd.colSpan = colSpan;
    emptyTd.className = "empty-cell";
    emptyTd.textContent = message;
    emptyTr.appendChild(emptyTd);
    tbody.appendChild(emptyTr);
  }

  function initOverview(data, common) {
    var tbody = document.getElementById("headline-tbody");
    var tierEl = document.getElementById("overview-tier");
    var kindEl = document.getElementById("filter-kind");
    var commEl = document.getElementById("filter-commercial");
    var shapeEl = document.getElementById("filter-shape");
    var countEl = document.getElementById("overview-count");
    var chartEl = document.getElementById("cost-accuracy-chart");
    var detailEl = document.getElementById("chart-detail");
    var sortBtns = Array.prototype.slice.call(document.querySelectorAll(".sort-btn"));
    if (!tbody || !tierEl) {
      return;
    }

    var speedByModel = buildSpeedLookup(data.speed_cost_matrix);
    var sortState = { key: "cost", dir: "asc" };

    function update() {
      var tier = tierEl.value || "on_demand";
      var kindFilter = kindEl ? kindEl.value : "";
      var commFilter = commEl ? commEl.value : "";
      var shapeFilter = shapeEl ? shapeEl.value : "";

      var rows = [];
      (data.models || []).forEach(function (model) {
        if (!model) { return; }
        var lic = model.license || {};
        var comm = lic.commercial_use || "unknown";
        if (kindFilter && model.kind !== kindFilter) { return; }
        if (commFilter && comm !== commFilter) { return; }
        var resolved = resolveOverviewEntry(model, speedByModel, tier, shapeFilter);
        if (resolved) {
          rows.push({ model: model, comm: comm, spdx: lic.spdx || "", resolved: resolved });
        }
      });

      sortRows(rows, sortState);
      common.clearNode(tbody);
      if (rows.length === 0) {
        renderEmptyRow(tbody, 7, "No models match the active filters.");
      } else {
        rows.forEach(function (item) { tbody.appendChild(buildOverviewRowEl(item, common)); });
      }

      var tierLabel = common.TIER_LABELS[tier] || tier;
      if (countEl) {
        countEl.textContent = "Showing " + rows.length + " model(s) at " + tierLabel + " pricing.";
      }
      if (window.OCRBenchChart) {
        var pts = rows.map(function (item) {
          return {
            id: item.model.id,
            name: item.model.name || item.model.id,
            version: item.model.model_version || "",
            shape: item.resolved.shape,
            pps: item.resolved.pps || 0,
            cost: item.resolved.cost,
            accuracy: item.resolved.acc
          };
        });
        window.OCRBenchChart.renderCostAccuracyChart(chartEl, detailEl, pts, tierLabel);
      }
    }

    sortBtns.forEach(function (btn) {
      btn.addEventListener("click", function () {
        var key = btn.getAttribute("data-sort-key") || "cost";
        if (sortState.key === key) {
          sortState.dir = sortState.dir === "asc" ? "desc" : "asc";
        } else {
          sortState.key = key;
          sortState.dir = key === "accuracy" || key === "speed" ? "desc" : "asc";
        }
        sortBtns.forEach(function (other) {
          if (other.parentElement) {
            other.parentElement.setAttribute(
              "aria-sort",
              other === btn ? (sortState.dir === "asc" ? "ascending" : "descending") : "none"
            );
          }
        });
        update();
      });
    });

    [tierEl, kindEl, commEl, shapeEl].forEach(function (ctrl) {
      if (ctrl) { ctrl.addEventListener("change", update); }
    });
    update();
  }

  document.addEventListener("DOMContentLoaded", function () {
    var common = window.OCRBenchCommon;
    var data = common && common.readEmbeddedData();
    if (data) {
      initOverview(data, common);
    }
  });
})();
