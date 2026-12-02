"""OCR adapter for Tesseract CLI 5.5.5 using documented --oem 1 --psm 3 flags."""

from __future__ import annotations

import csv
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from ocrbench.runner.contract import (
    AdapterBase,
    ModelRuntimeConfig,
    PageInput,
    PageResult,
    PermanentFailureError,
)


def parse_tesseract_tsv(tsv_text: str) -> list[dict[str, Any]]:
    """Parse Tesseract TSV output into normalized word bounding-box dicts."""
    boxes: list[dict[str, Any]] = []
    lines = tsv_text.splitlines()
    if not lines:
        return boxes
    reader = csv.DictReader(lines, delimiter="\t")
    for row in reader:
        if row.get("level") != "5":
            continue
        text = (row.get("text") or "").strip()
        if not text:
            continue
        try:
            left = int(row["left"])
            top = int(row["top"])
            width = int(row["width"])
            height = int(row["height"])
            conf = float(row.get("conf") or -1.0)
        except (KeyError, TypeError, ValueError):
            continue
        boxes.append(
            {
                "text": text,
                "bbox": [left, top, left + width, top + height],
                "conf": conf,
            }
        )
    return boxes


class TesseractAdapter(AdapterBase):
    """Subprocess adapter running `tesseract stdin <outbase>` per page."""

    def __init__(self, config: ModelRuntimeConfig, weights_dir: Path | None = None) -> None:
        super().__init__(config, weights_dir=weights_dir)
        self._binary = "tesseract"
        self._version_str = "unknown"
        self._tessdata_dir: str | None = None
        self._weights_source = "baked_in"

    def load(self) -> None:
        resolved = shutil.which(self._binary)
        if not resolved:
            raise PermanentFailureError("model_error", "tesseract binary not found on PATH")
        self._binary = resolved

        proc = subprocess.run(
            [self._binary, "--version"], capture_output=True, text=True, check=False
        )
        if proc.returncode != 0:
            raise PermanentFailureError(
                "model_error", f"tesseract --version failed: {proc.stderr.strip()}"
            )
        first_line = (proc.stdout or proc.stderr).splitlines()[0].strip()
        self._version_str = first_line.replace("tesseract ", "").strip()

        self._tessdata_dir = self._resolve_tessdata_dir()
        if self._tessdata_dir is None:
            raise PermanentFailureError("model_error", "Unable to locate eng.traineddata")

    def _resolve_tessdata_dir(self) -> str | None:
        candidates: list[tuple[Path, str]] = []
        if self.weights_dir is not None:
            candidates.append((self.weights_dir / "tessdata_fast", "weights_dir"))
            candidates.append((self.weights_dir, "weights_dir"))
        env_prefix = os.environ.get("TESSDATA_PREFIX")
        if env_prefix:
            candidates.append((Path(env_prefix), "baked_in"))
        for default_dir in (
            Path("/usr/local/share/tessdata"),
            Path("/usr/share/tesseract-ocr/5/tessdata"),
            Path("/usr/share/tessdata"),
        ):
            candidates.append((default_dir, "baked_in"))

        for directory, source in candidates:
            if (directory / "eng.traineddata").is_file():
                self._weights_source = source
                return str(directory)
        return None

    def _build_command(self, out_base: Path) -> list[str]:
        extra = [str(x) for x in (self.config.effective_settings.get("extra_args") or ())]
        if not extra:
            extra = ["--oem", "1", "--psm", "3", "-l", "eng"]
        cmd = [self._binary, "stdin", str(out_base), *extra]
        if self._tessdata_dir:
            cmd.extend(["--tessdata-dir", self._tessdata_dir])
        cmd.append("txt")
        if self.config.returns_boxes:
            cmd.append("tsv")
        return cmd

    def infer_page(self, page: PageInput) -> PageResult:
        with tempfile.TemporaryDirectory(prefix="tess_page_") as tmp_dir:
            out_base = Path(tmp_dir) / "out"
            cmd = self._build_command(out_base)
            proc = subprocess.run(
                cmd,
                input=page.image_bytes,
                capture_output=True,
                check=False,
            )
            if proc.returncode != 0:
                err_msg = proc.stderr.decode("utf-8", errors="replace").strip()
                return PageResult(
                    markdown="",
                    status="failed",
                    error=f"tesseract exited {proc.returncode}: {err_msg}",
                )
            txt_path = Path(f"{out_base}.txt")
            text = (
                txt_path.read_text(encoding="utf-8", errors="replace") if txt_path.is_file() else ""
            )
            boxes: list[dict[str, Any]] | None = None
            if self.config.returns_boxes:
                tsv_path = Path(f"{out_base}.tsv")
                if tsv_path.is_file():
                    boxes = parse_tesseract_tsv(
                        tsv_path.read_text(encoding="utf-8", errors="replace")
                    )
            return PageResult(markdown=text.strip(), boxes=boxes, status="ok")

    def engine_version(self) -> str:
        return f"tesseract-{self._version_str}"

    def library_versions(self) -> dict[str, str]:
        return {"tesseract": self._version_str}

    def resolved_weights(self) -> list[dict[str, str]]:
        return [
            {
                "id": w.id,
                "revision": w.revision,
                "source_used": self._weights_source,
            }
            for w in self.config.weights
        ]
