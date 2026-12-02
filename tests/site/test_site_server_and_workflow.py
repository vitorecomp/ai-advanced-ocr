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


def test_pages_workflow_skips_cleanly_without_results(tmp_path: Path) -> None:
    raw = yaml.safe_load(PAGES_WORKFLOW.read_text(encoding="utf-8"))
    build_job = raw["jobs"]["build"]
    deploy_job = raw["jobs"]["deploy"]

    assert build_job["outputs"]["has_results"] == "${{ steps.check_results.outputs.has_results }}"
    assert deploy_job["if"] == "needs.build.outputs.has_results == 'true'"

    steps = build_job["steps"]
    check_step = next(s for s in steps if s.get("id") == "check_results")
    for step in steps[2:]:
        assert step.get("if") == "steps.check_results.outputs.has_results == 'true'"

    # Run the check_results script in an empty repo root -> exits 0, has_results=false, notice.
    gh_out_empty = tmp_path / "out_empty"
    gh_out_empty.write_text("", encoding="utf-8")
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    res_empty = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", check_step["run"]],
        cwd=str(empty_repo),
        env={"GITHUB_OUTPUT": str(gh_out_empty), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_empty.returncode == 0
    assert "skipping GitHub Pages build and deploy" in res_empty.stdout
    assert "has_results=false" in gh_out_empty.read_text(encoding="utf-8")

    # Add a JSON result under results/tests/accuracy/ -> exits 0, has_results=true.
    acc_dir = empty_repo / "results" / "tests" / "accuracy"
    acc_dir.mkdir(parents=True)
    (acc_dir / "docling__sample__0123456789ab.json").write_text("{}", encoding="utf-8")
    gh_out_pop = tmp_path / "out_pop"
    gh_out_pop.write_text("", encoding="utf-8")
    res_pop = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", check_step["run"]],
        cwd=str(empty_repo),
        env={"GITHUB_OUTPUT": str(gh_out_pop), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_pop.returncode == 0
    assert "has_results=true" in gh_out_pop.read_text(encoding="utf-8")
