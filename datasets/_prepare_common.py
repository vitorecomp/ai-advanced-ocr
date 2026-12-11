"""Shared helpers for dataset download verification, PDF rendering, and manifests."""

from __future__ import annotations

import hashlib
import http.client
import json
import shutil
import struct
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_CRITICAL_PNG_CHUNKS = frozenset({b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS"})


def strip_png_metadata(png_bytes: bytes) -> bytes:
    """Strip ancillary/timestamp PNG chunks so identical renders hash identically."""
    if not png_bytes.startswith(_PNG_SIGNATURE):
        raise ValueError("Not a valid PNG byte stream")
    out = bytearray(_PNG_SIGNATURE)
    pos = len(_PNG_SIGNATURE)
    while pos + 12 <= len(png_bytes):
        length = struct.unpack(">I", png_bytes[pos : pos + 4])[0]
        ctype = png_bytes[pos + 4 : pos + 8]
        data_end = pos + 8 + length
        if data_end + 4 > len(png_bytes):
            break
        data = png_bytes[pos + 8 : data_end]
        if ctype in _CRITICAL_PNG_CHUNKS:
            crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
            out.extend(struct.pack(">I", length) + ctype + data + struct.pack(">I", crc))
        if ctype == b"IEND":
            break
        pos = data_end + 4
    return bytes(out)


def sha256_file(path: Path) -> str:
    """Compute lowercase SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_checksums(checksums_path: Path) -> dict[str, str]:
    """Parse a standard '<sha256>  <relpath>' checksum file."""
    if not checksums_path.is_file():
        raise FileNotFoundError(f"Checksums file not found: {checksums_path}")
    expected: dict[str, str] = {}
    for raw_line in checksums_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            raise ValueError(f"Malformed checksum line in {checksums_path}: {raw_line}")
        expected[parts[1].strip()] = parts[0].strip().lower()
    return expected


def verify_checksums(root_dir: Path, expected: dict[str, str]) -> list[str]:
    """Verify every expected file exists under root_dir and matches its SHA-256."""
    errors: list[str] = []
    for rel_path, expected_sha in sorted(expected.items()):
        target = root_dir / rel_path
        if not target.is_file():
            errors.append(f"missing file: {rel_path}")
            continue
        actual_sha = sha256_file(target)
        if actual_sha != expected_sha:
            errors.append(
                f"checksum mismatch for {rel_path}: expected {expected_sha}, got {actual_sha}"
            )
    return errors


def download_url(
    url: str,
    dest_path: Path,
    expected_sha256: str | None = None,
    label: str | None = None,
    timeout: int = 120,
) -> Path:
    """Download a file from URL if missing or hash-mismatched, verifying SHA-256."""
    if dest_path.is_file() and expected_sha256 and sha256_file(dest_path) == expected_sha256:
        return dest_path
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "ocrbench-prepare/1.0"})
    tmp_path = dest_path.with_suffix(dest_path.suffix + ".tmp")
    last_exc: Exception | None = None
    attempts = 5
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp, tmp_path.open("wb") as out:
                shutil.copyfileobj(resp, out)
            last_exc = None
            break
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
            last_exc = exc
            if tmp_path.exists():
                tmp_path.unlink()
            if attempt < attempts - 1:
                time.sleep(2.0 * (attempt + 1))
    if last_exc is not None:
        raise last_exc
    tmp_path.replace(dest_path)
    if expected_sha256:
        actual = sha256_file(dest_path)
        if actual != expected_sha256:
            name = label or dest_path.name
            raise ValueError(
                f"Downloaded {name} failed SHA-256 check: {actual} != {expected_sha256}"
            )
    return dest_path


def download_hf_file(
    repo_id: str,
    revision: str,
    rel_path: str,
    dest_path: Path,
    expected_sha256: str | None = None,
) -> Path:
    """Download one dataset file from Hugging Face Hub if missing or hash-mismatched."""
    encoded_path = urllib.parse.quote(rel_path.lstrip("/"), safe="/-._~")
    url = f"https://huggingface.co/datasets/{repo_id}/resolve/{revision}/{encoded_path}"
    return download_url(url, dest_path, expected_sha256=expected_sha256, label=rel_path)


def download_hf_manifest_files(
    repo_id: str,
    revision: str,
    expected: dict[str, str],
    raw_dir: Path,
    workers: int = 4,
) -> None:
    """Download all files listed in expected checksums concurrently."""
    capped_workers = max(1, min(workers, 8))
    with ThreadPoolExecutor(max_workers=capped_workers) as pool:
        futures = [
            pool.submit(
                download_hf_file,
                repo_id,
                revision,
                rel_path,
                raw_dir / rel_path,
                sha,
            )
            for rel_path, sha in sorted(expected.items())
        ]
        for fut in futures:
            fut.result()


def render_pdf_page_to_png(
    pdf_path: Path,
    output_png: Path,
    dpi: int = 200,
    page_num: int = 1,
) -> Path:
    """Render a single PDF page to PNG at fixed DPI using pdftoppm."""
    if shutil.which("pdftoppm") is None:
        raise RuntimeError("pdftoppm binary not found on PATH; install poppler-utils")
    output_png.parent.mkdir(parents=True, exist_ok=True)
    prefix = output_png.with_suffix("")
    subprocess.run(
        [
            "pdftoppm",
            "-png",
            "-r",
            str(dpi),
            "-f",
            str(page_num),
            "-l",
            str(page_num),
            "-singlefile",
            str(pdf_path),
            str(prefix),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    if not output_png.is_file():
        raise FileNotFoundError(f"Expected rendered PNG not produced: {output_png}")
    output_png.write_bytes(strip_png_metadata(output_png.read_bytes()))
    return output_png


def canonical_pages_sha256(pages: list[dict[str, Any]]) -> str:
    """Compute canonical SHA-256 over page_id and image sha256 in fixed order."""
    canonical = [{"page_id": str(p["page_id"]), "sha256": str(p["sha256"])} for p in pages]
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def write_prepared_manifests(
    output_dir: Path,
    dataset_id: str,
    version: str,
    pages: list[dict[str, Any]],
) -> tuple[str, str]:
    """Write full manifest.json (local) and minimal model_manifest.json (for containers)."""
    full_manifest = {
        "dataset": dataset_id,
        "version": version,
        "pages": pages,
    }
    model_manifest = {
        "dataset": dataset_id,
        "version": version,
        "pages": [
            {"page_id": str(p["page_id"]), "rel_image_path": str(p["rel_image_path"])}
            for p in pages
        ],
    }
    full_path = output_dir / "manifest.json"
    model_path = output_dir / "model_manifest.json"
    full_path.write_text(json.dumps(full_manifest, indent=2) + "\n", encoding="utf-8")
    model_path.write_text(json.dumps(model_manifest, indent=2) + "\n", encoding="utf-8")
    return canonical_pages_sha256(pages), sha256_file(model_path)
