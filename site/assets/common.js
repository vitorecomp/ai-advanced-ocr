(function () {
  "use strict";

  var TIER_LABELS = {
    on_demand: "On-demand",
    flex_start: "Flex-start",
    spot: "Spot",
    cud_1y: "1Y CUD",
    cud_3y: "3Y CUD"
  };

  var KIND_LABELS = {
    ocr_vlm: "OCR VLM",
    pipeline: "Pipeline",
    cpu_classic: "Classic CPU",
    general_vlm: "General VLM"
  };

  function clearNode(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function readEmbeddedData() {
    var el = document.getElementById("bench-data");
    if (!el || !el.textContent) {
      return null;
    }
    try {
      return JSON.parse(el.textContent);
    } catch (_err) {
      return null;
    }
  }

  function fmtNum(val, decimals) {
    if (typeof val !== "number" || !isFinite(val)) {
      return "—";
    }
    return val.toFixed(decimals);
  }

  function fmtUsd(val, decimals) {
    if (typeof val !== "number" || !isFinite(val)) {
      return "—";
    }
    return "$" + val.toFixed(decimals);
  }

  function makeBadge(text, tone) {
    var span = document.createElement("span");
    span.className = "badge badge-" + tone;
    span.textContent = text;
    return span;
  }

  function makeModelLinkCell(modelId, label) {
    var td = document.createElement("td");
    var link = document.createElement("a");
    link.setAttribute("href", "./models/" + encodeURIComponent(modelId) + ".html");
    link.textContent = label || modelId;
    td.appendChild(link);
    return td;
  }

  window.OCRBenchCommon = {
    TIER_LABELS: TIER_LABELS,
    KIND_LABELS: KIND_LABELS,
    clearNode: clearNode,
    readEmbeddedData: readEmbeddedData,
    fmtNum: fmtNum,
    fmtUsd: fmtUsd,
    makeBadge: makeBadge,
    makeModelLinkCell: makeModelLinkCell
  };
})();
