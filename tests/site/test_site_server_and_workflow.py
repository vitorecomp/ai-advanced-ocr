"""Hermetic tests for local preview server, CLI entry point, and GitHub Pages workflow."""

import re
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

import yaml

from ocrbench.site import build_site, create_site_server

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SITE_DIR = REPO_ROOT / "site"
FIXTURE_DATA = REPO_ROOT / "tests" / "fixtures" / "site" / "sample_data.json"
PAGES_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "pages.yml"

_SHA40_RE = re.compile(r"^[^@]+@[0-9a-f]{40}$")


def test_local_preview_server_serves_over_loopback(tmp_path: Path) -> None:
    out = build_site(
        data_json_path=FIXTURE_DATA,
        site_dir=SITE_DIR,
        output_dir=tmp_path / "_site",
    )
    server = create_site_server(output_dir=out, port=0, host="127.0.0.1")
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for path in ("/index.html", "/data.json", "/results.csv", "/assets/overview.js"):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as resp:
                assert resp.status == 200
                body = resp.read().decode("utf-8")
                assert body
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_site_module_cli_help_and_build(tmp_path: Path) -> None:
    help_proc = subprocess.run(
        [sys.executable, "-m", "ocrbench.site", "--help"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert help_proc.returncode == 0
    assert "--data-json" in help_proc.stdout
    assert "--serve" in help_proc.stdout

    out_dir = tmp_path / "cli_site"
    build_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "ocrbench.site",
            "--data-json",
            str(FIXTURE_DATA),
            "--site-dir",
            str(SITE_DIR),
            "--output-dir",
            str(out_dir),
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert build_proc.returncode == 0
    assert (out_dir / "index.html").is_file()


def test_pages_workflow_triggers_pins_and_minimal_permissions() -> None:
    raw = yaml.safe_load(PAGES_WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    # PyYAML parses bare `on` as boolean True unless quoted, handle both safely.
    triggers = raw.get("on") if "on" in raw else raw.get(True)
    assert isinstance(triggers, dict)
    assert set(triggers.keys()) == {"push", "workflow_dispatch"}
    assert triggers["push"] == {"branches": ["main"]}

    assert raw.get("permissions") == {"contents": "read"}
    jobs = raw["jobs"]
    assert set(jobs.keys()) == {"build", "deploy"}
    assert jobs["deploy"]["permissions"] == {"pages": "write", "id-token": "write"}

    for job in jobs.values():
        for step in job["steps"]:
            uses = step.get("uses")
            if uses is not None:
                assert _SHA40_RE.match(uses), f"Action not pinned to 40-char SHA: {uses!r}"
            run_cmd = step.get("run", "")
            assert "gcloud" not in run_cmd
            assert "GOOGLE_APPLICATION_CREDENTIALS" not in run_cmd
