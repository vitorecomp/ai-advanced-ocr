# OCR Benchmark Design & Contracts (v2)

Contract specification for `ai-advanced-ocr`. All workers and modules build against this document.

## (a) Result Files, `results/` Layout & Run Ledgers

Directory layout under `results/`:

- `results/tests/{accuracy,speed,probe}/<model>__<target>__<test_key[:12]>.json`: public finished or permanently failed results (`<target>` is `<dataset>`, `<shape>`, or `probes`).
- `results/private/<dataset>/<model>__<dataset>__<test_key[:12]>.json`: private dataset results (`results/private/` is gitignored).
- `results/ledgers/<run_id>.json`: one ledger per run (`YYYYMMDDTHHMMSSZ_<8hex>`).

Statuses:

- `"finished"`: test completed (individual page failures still produce 0-byte outputs and are scored).
- `"failed_permanent"`: lasting failure (`oom`, `unsupported_shape`, `model_error`, `bad_output`, or >= 2 crash/timeout attempts as `crashed` / `timeout_exceeded`). Never retried unless `--force` or key changes.
- Preemption or a 1st crash/timeout leaves no final result file so the next run picks it up.

Common result envelope (all kinds):

```json
{
  "schema_version": 1,
  "test_key": "<64-char sha256>",
  "identity": { "...": "exact fields hashed into test_key" },
  "kind": "accuracy | speed | probe",
  "status": "finished | failed_permanent",
  "failure_reason": null,
  "model": "docling",
  "model_version": "2.155.0",
  "weights_revisions": [{"id": "main", "source": "huggingface", "repo": "...", "revision": "..."}],
  "image_digest": "sha256:...",
  "harness_version": "1",
  "created_at": "2026-12-02T06:00:00Z",
  "run_id": "20261202T060000Z_1a2b3c4d",
  "execution": {
    "shape": "l4",
    "machine_type": "g2-standard-8",
    "provisioning": "flex_start | spot | local",
    "region": "us-central1 | null",
    "zone": "us-central1-a | null",
    "cpu_platform": "Intel Cascade Lake",
    "gpu_model": "NVIDIA L4",
    "driver_version": "570.124.06",
    "startup_seconds": 42.1,
    "wall_seconds": 120.5,
    "peak_gpu_mem_mb": 8192,
    "cpu_util_pct": 45.0,
    "gpu_util_pct": 88.0
  }
}
```

When `status == "failed_permanent"`, `failure_reason` is `{"category": "oom | unsupported_shape | model_error | crashed | timeout_exceeded | bad_output", "message": "...", "detail": "..."}`. On cloud runs, `execution.region` and `execution.zone` record the actual failover placement (deriving `region` from `zone` if omitted); `"local"` leaves both `null` or omitted.

Kind-specific fields:

- **Accuracy (`kind: "accuracy"`)**: `dataset`, `dataset_version`, `pages: {total, succeeded, failed, cutoff, looped}`, `timings_summary: {total_inference_seconds, median_page_seconds, p95_page_seconds}`, `raw_outputs: {archive_name, archive_sha256, archive_tag, publishable}`, `scoring: null` at `collect` time, populated by `score` as `{scorer, scorer_version, scorer_commit, scorer_image_digest, scored_at, overall, metrics, by_doc_type}`.
- **Speed (`kind: "speed"`)**: `shape`, `speed_set_version`, `best_pages_in_flight`, `startup: {image_pull_seconds, weight_download_seconds, model_load_seconds, total_seconds}`, `sweep: [{pages_in_flight, duration_seconds, pages_processed, failed_pages, valid, pages_per_second, peak_gpu_mem_mb, cpu_util_pct, gpu_util_pct, status}]`, `passes: [{pass_index, pages_in_flight, pages_processed, failed_pages, valid, duration_seconds, pages_per_second, peak_gpu_mem_mb, cpu_util_pct, gpu_util_pct}]`, `summary: {valid, invalid_reason, pages_per_second_median, pages_per_second_min, pages_per_second_max, latency_p1_median_seconds, latency_p1_p95_seconds, failed_pages_total, cutoff_pages_total, looped_pages_total, cpu_bound}`. Any sweep step or pass with `failed_pages / pages_processed > 0.01` sets `valid: false`.
- **Probe (`kind: "probe"`)**: `probe_set_version`, `pages: {total, succeeded, failed}`, `timings_summary: {total_inference_seconds}`, `checks: {"bounding_boxes" | "figures_charts" | "forms": {declared, probe_status, scripted_passed, evidence, notes}}`.

Run ledger (`results/ledgers/<run_id>.json`, zero project/bucket/user identifiers):
`schema_version`, `run_id`, `started_at`, `finished_at`, `mode` (`cloud | local`), `region`, `tests_planned`, `tests_completed`, `tests_failed`, `estimated_total_cost_usd`, `machines: [{shape, provisioning, machine_type, count, runtime_seconds, estimated_cost_usd}]`.

Duplicate results across projects: the second result is not written; its headline metric is compared with the stored result and differences `> 1.5` accuracy points or `> 10%` speed are flagged.

## (b) Test Identity & Harness Version

`test_key` = SHA-256 hex digest of canonical JSON (`json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`).

Identity fields by kind (`model_settings` = normalized `serving` from `model.yaml`, excluding `pages_in_flight` + `max_pages_in_flight` for accuracy/probe tests, and excluding `pages_in_flight` + `accuracy_pages_in_flight` for speed tests; `weights_revisions` = sorted `[{id, source, repo, revision}]`; `image_digest` resolved from `images.lock.yaml`; `manifest_sha256` and `speed_set_sha256` = SHA-256 of canonical JSON `[{"page_id": ..., "sha256": ...}, ...]` covering every page ID and image SHA-256 in fixed order):

- **Accuracy**: `{kind, model, weights_revisions, image_digest, model_settings, dataset, dataset_version, manifest_sha256, harness_version}` (runs on `accuracy_shape`; `shape` and `scorer` excluded).
- **Speed**: `{kind, model, weights_revisions, image_digest, model_settings, shape, machine_type, gpu_type, gpu_count, speed_set_version, speed_set_sha256, harness_version}` (hardware fields from `infra/shapes.yaml`).
- **Probe**: `{kind, model, weights_revisions, image_digest, model_settings, probe_set_version, manifest_sha256, harness_version}`.

**Never in any key**: prices, price date, project ID, region, zone, provisioning model, run date, or scorer version.

Skip rule: a test is done iff its result file exists with `status` in `{"finished", "failed_permanent"}` and matching `test_key` (unless `--force`). Current `HARNESS_VERSION = "1"`.

## (c) Manifests, Image Lockfile & Reference Files

- `images.lock.yaml` (single tracked file holding the single-package registry prefix and resolved digests):
  `schema_version: 1`, `registry: ghcr.io/<owner>/<repo>`, `images: {models: {<id>: {image_name, tag, digest}}, scorers: {...}, prepare: {...}}`. All container images are published as tags (`<image_name>-<tag>`) of that single package and pulled by immutable digest `<registry>@<digest>`. Updated by `./bench lock-images` and committed by the user.
- `models/<name>/model.yaml`:
  `schema_version: 1`, `id`, `name`, `kind` (`ocr_vlm | pipeline | cpu_classic | general_vlm`), `wave` (`1 | 2`), `first_four` (bool), `enabled` (bool, default `true`), `model_version`, `adapter` (`"<module>:<class>"`), `license: {spdx, name, commercial_use ("yes"|"restricted"|"no"), url, notes}`, `weights: [{id, source (huggingface|github|pip|apt|url|none), repo, revision, gated (bool), size_gb, baked_in (bool)}]`, `container: {image_name, context_dir}`, `hardware: {supported_shapes, accuracy_shape (optional, default supported_shapes[0]), gpu_mem_min_gb}`, `serving: {engine, precision, max_pages_in_flight, accuracy_pages_in_flight, prompt, image_settings, env, extra_args}`, `capabilities: {output_formats, returns_boxes, bounding_boxes, figures_charts, forms, evidence_urls}`, optional `published_scores: [{dataset, version, metric, value, url}]` (excluded from `test_key`).
- `datasets/<name>/dataset.yaml`:
  `schema_version: 1`, `id`, `name`, `wave` (`1 | 2`), `kind` (`public | private | synthetic | probe`), `enabled` (bool, default `true`), `version`, `license: {spdx, name, allow_output_redistribution (bool), allow_image_redistribution (bool), url}`, `source: {type, url_or_repo, revision, prepare_script}`, `render: {dpi (int|null), longest_dim_px (optional), format ("png"), color ("rgb")}`, `page_count`, `doc_types`, `hashes: {manifest_sha256, checksums_file (optional), files (optional)}`, `scorer` (id, null for probe), `metrics: {headline, higher_is_better (bool), fields}`, `feature_mapping`. `manifest_sha256` hashes the canonical page list. Probe set lives at `datasets/probes/dataset.yaml`.
- Prepared dataset directory (`prepare` runs locally in a container as a plain CLI command):
  writes `manifest.json` (full local index with `doc_id`, `page_index`, `doc_type`, `sha256`), `model_manifest.json` (`{dataset, version, pages: [{page_id, rel_image_path}]}` only), `pages/<rel_image_path>`, and local-only `ground_truth/` (never uploaded to bucket).
- `datasets/speed_set.yaml`:
  `schema_version: 1`, `version`, `source_dataset`, `page_count: 500`, `pages: [{page_id, doc_type, rel_image_path, sha256}]` (prefix-balanced; canonical page-list SHA-256 enters speed `test_key`).
- `scorers/<name>/scorer.yaml`:
  `schema_version: 1`, `id`, `name`, `version`, `upstream: {repo_url, commit}`, `container: {image_name, context_dir}`, `command` (args accepting `--predictions-dir`, `--ground-truth-dir`, `--manifest`, `--output-json`), `metrics_schema: {overall_key, higher_is_better (bool), submetrics}`. No shape field needed.
- `infra/shapes.yaml`:
  `schema_version: 1`, `shapes: {<unambiguous_id>: {description, machine_type, vcpus, memory_gb, gpu: null|{type, count, memory_gb}, boot_disk: {type, size_gb, provisioned_iops (optional), provisioned_throughput_mbps (optional)}, provisioning_order, flex_start_wait_seconds, max_run_seconds, zones_by_region (optional: {<region>: [<zone>, ...]})}}`.
- `pricing/gcp/<YYYY-MM-DD>.yaml`:
  `schema_version: 1`, `effective_date`, `currency: "USD"`, `reference_region: "us-central1"`, `source: {method ("cloud_billing_catalog_api"|"public_pricing_pages"), catalog_captured_at, notes}`, `regions: {<region>: {<shape_id>: {available (bool), machine_type, flex_start_discount_eligible (optional), hourly_usd: null|{on_demand, flex_start, spot, cud_1y, cud_3y, cud_flexible_1y (optional), cud_flexible_3y (optional)}, components (optional)}}}`. Canonical cost comparisons remain anchored to `reference_region: "us-central1"` regardless of which region ran a test.

## (d) Adapter & Scorer Container Contracts

Every model image ships `ocrbench-runner` (`ocrbench/runner/`), never reads a baked `model.yaml`, runs with `--network=none` and `HF_HUB_OFFLINE=1`, and executes:

```text
ocrbench-runner --mode <accuracy|speed|probe> --input-dir /work/input --output-dir /work/output --model-config /work/input/model_config.json [--weights-dir /work/weights]
```

Inputs (`/work/input`, read-only):
- `manifest.json`: **only** `{dataset, version, pages: [{page_id, rel_image_path}]}`.
- `model_config.json`: effective runtime settings, `adapter`, and `weights` list passed by launcher.
- `pages/<rel_image_path>`, plus read-only `/work/weights` (baked or pre-fetched by host).

Outputs (`/work/output`, writable):
- `pages/<page_id>.md` (UTF-8 Markdown; 0-byte empty file on page failure—never dropped).
- `boxes/<page_id>.json` (optional when `returns_boxes` is true).
- `timings.jsonl`: `{page_id, pass_index, pages_in_flight, status ("ok"|"failed"|"cutoff"|"looped"), inference_seconds, input_bytes, output_chars, error}` (`inference_seconds`: image-in-memory to final Markdown only).
- `run_meta.json`: `{mode, status ("finished"|"failed_permanent"), failure_reason, model_load_seconds, warmup_seconds, wall_seconds, peak_gpu_mem_mb, cpu_util_pct, gpu_util_pct, effective_settings, weights_resolved: [{id, revision, source_used}], manifest_sha256, engine_version, library_versions}`. The runner computes `manifest_sha256` over the actual image bytes read in manifest order; `collect` refuses results if `effective_settings`, `weights_resolved`, or `manifest_sha256` disagrees with `identity`.
- `speed_summary.json` (speed mode): `{best_pages_in_flight, valid, invalid_reason, sweep, passes, latency_p1_median_seconds, latency_p1_p95_seconds, cpu_bound}`. Protocol: warmup -> sweep `[1,2,4,8,16,32,64]` for 120s each -> 3 passes over full speed set (min 300s repeating full passes if faster, cap 1200s per pass).

Exit codes: `0` = finished, `2` = lasting failure (`oom` at `pif=1`, `unsupported_shape`, `model_error`), `1`/other/`124` = crash or timeout.

Scorer container runs locally in `podman`/`docker` (cache first, then Release archive) with `--predictions-dir`, `--ground-truth-dir`, `--manifest`, and `--output-json`, scoring empty `.md` files as empty output and writing `{scorer, scorer_version, scorer_commit, overall, metrics, by_doc_type}`. `score` re-scores whenever `scoring` is null or `scorer_commit` / `scorer_image_digest` differs from `scorer.yaml` / `images.lock.yaml`.

## (e) Launcher & Boot Script Contract

Working bucket layout (`gs://<working_bucket>/`):
- `datasets/<dataset>/<manifest_sha256[:12]>/`: `manifest.json` (`model_manifest.json` content only), `pages/...` (no `ground_truth/`).
- `speed-sets/<speed_set_sha256[:12]>/`: `manifest.json`, `pages/...`.
- `weights/<repo>/<revision>/`: optional weights cache.
- `locks/active_run.json`: `{run_id, started_at, ttl_seconds}`.
- `runs/<run_id>/jobs/<machine_name>.json` and `runs/<run_id>/machines/<machine_name>/startup.log` (uploaded on every exit path; no SSH).
- `tests/<test_key>/`: `outputs/`, `logs/`, `attempts/<n>.json`, and final `DONE.json` or `FAILED_PERMANENT.json`. `plan` and `collect` harvest any `tests/<test_key>/DONE.json` or `tests/<test_key>/FAILED_PERMANENT.json` across runs before launching new VMs; `collect` caches raw outputs locally under `.bench_work/archives/`.

Instance metadata & Terraform templates: `ocrbench-job-uri`, `ocrbench-bucket`, `ocrbench-machine-name`, `ocrbench-zone`, optional `ocrbench-hf-secret`. Terraform builds one global VPC, per-region subnetworks/NAT (`subnetworks_by_region`, keeping `subnetwork_self_link` for primary `region`), and regional `instance_templates["<region>__<shape>_<flex|spot>"]` (legacy `<shape>_<flex|spot>` fallback). Launcher selects `(region, zone)` candidates from `region`, `zone`, and `regions` (filtered by `zones_by_region`), sweeps immediate Flex-start (`request_valid_for_duration=0`) across candidates, then Spot, then bounded Flex-start wait if `flex_start_wait_seconds > 0`, deprioritizing failed/preempted zones on retries.

Job list JSON (`jobs/<machine_name>.json`):
`{schema_version: 1, run_id, machine_name, shape, machine_type, provisioning, gpu (bool), hf_secret_name, tests: [{test_key, kind, model, image_ref, input_gcs_uri, output_gcs_uri, model_config, weights, timeout_seconds}]}`.

Boot script (`infra/startup/runner.sh`): verifies GPU (`nvidia-smi`) & `podman`; handles Secure Boot NVIDIA driver reboot guard (disarming `EXIT` self-delete trap for that reboot only, otherwise `EXIT` trap self-deletes VM and uploads `startup.log`); downloads job list; skips tests with existing `DONE.json`/`FAILED_PERMANENT.json`; fetches non-baked weights into `/work/weights` (using HF Secret Manager token strictly on host when `gated: true`); runs `podman run --network=none` with `/work/input:ro`, `/work/weights:ro`, `/work/output:rw` (plus `--device nvidia.com/gpu=all` if `gpu: true`); uploads `outputs/` and `logs/`. On exit `0`: writes `DONE.json`; on exit `2`: writes `FAILED_PERMANENT.json`; on crash/timeout (`124`): writes `attempts/<n>.json` (`{run_id, attempt, exit_code, timed_out, log_tail, finished_at}`), promoting the 2nd attempt to `FAILED_PERMANENT.json` (`crashed` or `timeout_exceeded`). Markers include `{test_key, run_id, attempt, status, exit_code, finished_at, machine_name, region, zone, shape, machine_type, provisioning, cpu_platform, gpu_model, driver_version, image_pull_seconds, weight_download_seconds, weights_source, wall_seconds, failure_reason}` (where `region` is derived as `${SELF_ZONE%-*}` and `zone` is authoritative `SELF_ZONE`).

## (f) Report Data Contract

`ocrbench/report/` builds one canonical JSON (`reports/latest/data.json`) from `results/tests/`, manifests, `infra/shapes.yaml`, and the active price file. Both `reports/latest/report.md` (plus `README.md` table and charts) and `site/` render solely from this JSON.

Top-level keys: `schema_version`, `generated_at`, `results_date`, `price_date`, `price_region`, `coverage: {models_done, models_total, wave, is_partial}`, `validation_gate: {passed, required_count: 2, tolerance_points: 1.5, checks}`, `models`, `speed_cost_matrix`, `accuracy_by_dataset`, `features` (`provenance: "measured" | "declared"`), `robustness`, `examples` (only from redistributable datasets; unescaped in JSON, HTML-escaped by renderers), `method`.

Cost formulas:
- `cost_per_1k_pages = hourly_price / (pages_per_second * 3600) * 1000`
- `job_cost(N) = hourly_price * (startup_seconds + N / pages_per_second) / 3600`

## (g) `./bench` CLI, Local Config & Private Datasets

Subcommands (`--help` on all; flags for every prompt; `--yes` skips confirmations; `--regions` comma-separated or repeatable on `init`, `infra`, `launch`, `run`, `down`):
`init`, `infra`, `prepare`, `plan`, `launch`, `collect`, `score`, `lock-images`, `report`, `publish` (`--push` explicit), `run` (`--local` runs local fake-model end-to-end without cloud), `status`, `down`, `check`.

Local config (`.bench.local.yaml`, gitignored): `project_id`, `region`, `zone`, `regions` (defaults to `["us-central1", "us-east1", "us-east4", "us-west1", "us-west4", "europe-west4"]` when absent), `working_bucket`, `state_bucket`, optional `private_datasets`. Private datasets write results only to `results/private/<dataset>/` (gitignored), never publish archives, and never enter public reports or the website.

## (h) Developer Setup & `./bench check`

Requires Python `>= 3.11` and local `.venv/` (gitignored): `python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"` (or `--without-pip` + `get-pip.py` if `ensurepip` is absent). Extras in `pyproject.toml`: `[dev]`, `[runner]`, `[scoring]`, `[report]`, `[site]`, `[cloud]`.

`./bench check` runs: `ruff check .`, `ruff format --check .`, `mypy ocrbench tests`, `pytest` (hermetic), and when `infra/*.tf` exists: `terraform fmt -check -recursive infra/`, `terraform -chdir=infra init -backend=false`, `terraform -chdir=infra validate` (plus `tflint` if installed).
