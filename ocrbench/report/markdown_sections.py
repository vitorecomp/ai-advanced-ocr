"""Markdown formatting helpers and sections 5-8 for ocrbench.report."""

import re
from collections.abc import Mapping
from typing import Any

_BACKTICK_RUN_RE = re.compile(r"`+")


def fmt_num(val: Any, digits: int = 2, prefix: str = "", suffix: str = "") -> str:
    """Format a finite numeric value or return an em-dash."""
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return "—"
    return f"{prefix}{float(val):.{digits}f}{suffix}"


def esc_cell(text: Any) -> str:
    """Escape pipes and newlines inside Markdown table cells."""
    if text is None:
        return "—"
    return str(text).replace("|", "\\|").replace("\n", " ").strip() or "—"


def safe_code_fence(text: str, lang: str = "markdown") -> str:
    """Wrap untrusted text in a backtick fence longer than any run inside text."""
    runs = [len(m.group(0)) for m in _BACKTICK_RUN_RE.finditer(text)]
    fence = "`" * max(4, (max(runs) + 1) if runs else 4)
    body = text.rstrip("\n")
    return f"{fence}{lang}\n{body}\n{fence}"


def md_table(headers: list[str], rows: list[list[str]]) -> str:
    """Render a GFM Markdown table."""
    if not rows:
        return "_No entries recorded._\n"
    sep = ["---"] * len(headers)
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(sep) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(esc_cell(c) for c in row) + " |")
    return "\n".join(lines) + "\n"


def render_features_section(data: Mapping[str, Any]) -> str:
    """Render the Feature Table report block with measured/declared labels and caveat."""
    lines = ["## 5. Feature Table", ""]
    feat = data.get("features") or {}
    caveat = feat.get("caveat")
    if caveat:
        lines.append(f"> **Known Limit:** {caveat}")
        lines.append("")

    feat_rows = feat.get("rows") or []
    cols = feat.get("columns") or []
    if not feat_rows:
        lines.append("_No models recorded yet._\n")
        return "\n".join(lines)

    headers = ["Feature"] + [str(r.get("model_name", r.get("model"))) for r in feat_rows]
    table_rows: list[list[str]] = []
    for col in cols:
        col_id = str(col["id"])
        row_cells = [str(col["label"])]
        for r in feat_rows:
            cell = (r.get("cells") or {}).get(col_id) or {}
            prov = str(cell.get("provenance", "declared"))
            val = cell.get("value")
            val_str = "—" if val is None or val == "" else str(val)
            row_cells.append(f"{val_str} [{prov}]")
        table_rows.append(row_cells)

    lines.append(md_table(headers, table_rows))
    return "\n".join(lines)


def render_robustness_section(data: Mapping[str, Any]) -> str:
    """Render the Robustness report block (failed, cutoff, looped, CPU-bound)."""
    lines = ["## 6. Robustness", ""]
    rows: list[list[str]] = []
    for r in data.get("robustness", []):
        reason = r.get("failure_reason") or {}
        reason_str = (
            f"{reason.get('category')}: {reason.get('message')}"
            if isinstance(reason, Mapping) and reason.get("category")
            else "—"
        )
        rows.append(
            [
                str(r.get("model_name", r.get("model"))),
                str(r.get("test_kind", "")),
                str(r.get("target", "")),
                str(r.get("status", "")),
                str(r.get("pages_total", 0)),
                str(r.get("pages_succeeded", 0)),
                str(r.get("pages_failed", 0)),
                str(r.get("pages_cutoff", 0)),
                str(r.get("pages_looped", 0)),
                f"{float(r.get('failed_rate', 0.0)) * 100.0:.2f}%",
                "YES" if r.get("cpu_bound") else "no",
                reason_str,
            ]
        )
    lines.append(
        md_table(
            [
                "Model",
                "Test Kind",
                "Target",
                "Status",
                "Total",
                "Succeeded",
                "Failed",
                "Cut-off",
                "Looped",
                "Failed Rate",
                "CPU-Bound",
                "Failure Reason",
            ],
            rows,
        )
    )
    return "\n".join(lines)


def render_examples_section(data: Mapping[str, Any]) -> str:
    """Render the Examples report block in fenced code blocks from redistributable sets."""
    lines = ["## 7. Examples", ""]
    examples = data.get("examples") or []
    if not examples:
        lines.append("_No redistributable failure or sample examples available in this report._\n")
        return "\n".join(lines)

    lines.append(
        "Outputs shown below come strictly from datasets allowing both output and image "
        "redistribution, and are rendered inside fenced code blocks."
    )
    lines.append("")
    for ex in examples:
        lines.append(
            f"### `{ex.get('dataset')}` — `{ex.get('page_id')}` "
            f"({ex.get('doc_type', 'unknown')}) — {ex.get('model_name', ex.get('model'))}"
        )
        lines.append("")
        if ex.get("notes"):
            lines.append(f"Note: {ex['notes']}")
            lines.append("")
        if ex.get("image_path"):
            lines.append(f"Image: `{ex['image_path']}`")
            lines.append("")
        lines.append("**Ground Truth:**")
        lines.append("")
        lines.append(safe_code_fence(str(ex.get("ground_truth", ""))))
        lines.append("")
        lines.append("**Model Output:**")
        lines.append("")
        lines.append(safe_code_fence(str(ex.get("prediction", ""))))
        lines.append("")
    return "\n".join(lines)


def _render_method_shapes_and_datasets(method: Mapping[str, Any]) -> list[str]:
    lines: list[str] = []
    shapes = method.get("shapes") or {}
    if shapes:
        lines.extend(["### Machine Shapes", ""])
        shape_rows = []
        for sid, spec in sorted(shapes.items()):
            gpu = spec.get("gpu")
            gpu_str = (
                f"{gpu.get('count', 1)}x {gpu.get('type')} ({gpu.get('memory_gb')} GB)"
                if isinstance(gpu, Mapping)
                else "None"
            )
            shape_rows.append(
                [
                    sid,
                    str(spec.get("machine_type", "")),
                    str(spec.get("vcpus", "")),
                    f"{spec.get('memory_gb', '')} GB",
                    gpu_str,
                    ", ".join(spec.get("provisioning_order", [])),
                ]
            )
        lines.append(
            md_table(
                ["Shape", "Machine Type", "vCPUs", "RAM", "GPU", "Provisioning"],
                shape_rows,
            )
        )

    datasets = method.get("datasets") or []
    if datasets:
        lines.extend(["### Datasets", ""])
        ds_rows = [
            [
                str(d.get("id")),
                str(d.get("version")),
                str(d.get("wave")),
                str(d.get("page_count")),
                str(d.get("license_spdx") or "none"),
                "yes" if d.get("allow_output_redistribution") else "no",
                "yes" if d.get("allow_image_redistribution") else "no",
            ]
            for d in datasets
        ]
        lines.append(
            md_table(
                [
                    "Dataset",
                    "Version",
                    "Wave",
                    "Pages",
                    "License",
                    "Redistribute Outputs",
                    "Redistribute Images",
                ],
                ds_rows,
            )
        )
        attr_rows = [
            [
                str(attr.get("dataset_name") or d.get("id")),
                str(attr.get("license_spdx") or "none"),
                str(attr.get("license_name") or "—"),
                str(attr.get("license_url") or "—"),
                str(attr.get("source_url") or "—"),
            ]
            for d in datasets
            for attr in [d.get("attribution")]
            if isinstance(attr, Mapping)
        ]
        if attr_rows:
            lines.extend(["### Published Output Attribution", ""])
            lines.append(
                md_table(
                    ["Dataset", "License SPDX", "License Name", "License URL", "Source URL"],
                    attr_rows,
                )
            )
    return lines


def render_method_section(data: Mapping[str, Any]) -> str:
    """Render the Method report block (validation gate, shapes, datasets, reproduction)."""
    lines = ["## 8. Method", ""]
    method = data.get("method") or {}
    gate = data.get("validation_gate") or {}
    p_date = method.get("price_date", data.get("price_date"))
    p_reg = method.get("price_region", data.get("price_region"))
    lines.append(
        f"- **Harness version:** `{method.get('harness_version', '1')}`\n"
        f"- **Results date:** `{method.get('results_date', data.get('results_date'))}`\n"
        f"- **Price date & reference region:** `{p_date}` (`{p_reg}`)"
    )
    lines.append("")

    checks = gate.get("checks") or []
    if checks:
        lines.extend(["### Validation Gate Checks", ""])
        gate_rows = [
            [
                str(c.get("model_name", c.get("model"))),
                str(c.get("dataset")),
                fmt_num(c.get("published_score"), 2),
                fmt_num(c.get("measured_score"), 2),
                fmt_num(c.get("diff"), 2),
                "PASS" if c.get("passed") else "FAIL",
            ]
            for c in checks
        ]
        lines.append(
            md_table(
                ["Model", "Dataset", "Published", "Measured", "Abs Diff", "Status"],
                gate_rows,
            )
        )

    lines.extend(_render_method_shapes_and_datasets(method))

    limits = method.get("known_limits") or []
    if limits:
        lines.extend(["### Known Limits", ""])
        lines.extend(f"- {item}" for item in limits)
        lines.append("")

    cmds = method.get("reproduce_commands") or []
    if cmds:
        lines.extend(["### Reproduce", ""])
        lines.append(safe_code_fence("\n".join(str(c) for c in cmds), lang="bash"))
        lines.append("")

    return "\n".join(lines)
