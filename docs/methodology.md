# Benchmark Methodology

This document defines the measurement protocol, cost formulas, validation rules, and reproducibility guarantees for `ai-advanced-ocr`.

## 1. Scope and Task Definition

Every model performs visual OCR on a common task: **page image in, Markdown out**.

- All pages are rendered to RGB PNG/JPEG images before inference. Models never receive embedded PDF text streams.
- Inside the container, `ocrbench-runner` receives only `/work/input/manifest.json` (`dataset`, `version`, and ordered `{page_id, rel_image_path}` entries), `/work/input/model_config.json`, `/work/input/pages/`, and read-only `/work/weights`.
- Containers run offline with `--network=none` and `HF_HUB_OFFLINE=1`.
- Managed cloud OCR APIs are out of scope.

## 2. Accuracy Protocol and Validation Gate

- **One test per `(model, dataset)`**: Executed once on the model's `accuracy_shape` (`hardware.accuracy_shape`, defaulting to `hardware.supported_shapes[0]`), since accuracy does not vary with machine size.
- **No dropped pages**: If a model fails on a page, `ocrbench-runner` writes a 0-byte `<page_id>.md` file and records the page status (`failed`, `cutoff`, or `looped`) in `timings.jsonl`. Official scorers score empty files as zero output rather than dropping hard pages.
- **Offline pinned scorers**: Official dataset scorers run locally in isolated `--network=none` containers pinned to upstream commits:
  - `OmniDocBench` (`scorers/omnidocbench/`): `https://github.com/opendatalab/OmniDocBench` commit `3b9b0bb6c778fff2a28c9123e2616443f1888296` (`v1.6.0`).
  - `olmOCR-bench` (`scorers/olmocr_bench/`): `https://github.com/allenai/olmocr` commit `f7cfe4c22098b154c76b6ec950d1c0a464eecf8d`.
  - `READoc` (`scorers/readoc/`): `https://github.com/icip-cas/READoc` commit `afa047715184ac319046ce0230a6109cd270e6fc`.
  - `MDPBench` (`scorers/mdpbench/`): `https://github.com/Yuliang-Liu/MultimodalOCR` commit `5770b5c93855027207b3d6511f11d108853a18c3`.
  - `BRESSAY` (`scorers/bressay/`), `portuguese` (`scorers/portuguese/`), and `sample` (`scorers/sample/`): deterministic containerized/local scorers using character/word edit distance against ground-truth text.
- **Validation gate**: Before headline numbers are treated as verified, at least **2 models** must match their authors' published **OmniDocBench** score (on the matching dataset version) within **1.5 points**, or the report documents the gap.

## 3. Speed Protocol

Speed is measured on the 500-page prefix-balanced speed set (`datasets/speed_set.yaml`, version `v1.6_500`), sampled from OmniDocBench across all 10 document types.

For each `(model, supported_shape)` pair (`ocrbench/runner/speed.py`):

1. **Load and warmup**: Load weights and run warmup pages outside the timed span.
2. **Concurrency sweep**: Sweep `pages_in_flight` across `1, 2, 4, 8, 16, 32, 64` (capped by `serving.max_pages_in_flight`) for up to `120s` per step, stopping on OOM (for `pif > 1`) or when throughput drops.
3. **Three measured passes**: Run 3 measured passes at `best_pages_in_flight`. Each pass executes full cycles over the speed set for at least `300s`, capped at `1200s` per pass.
4. **Timed span**: `inference_seconds` measures strictly from the page image in memory to the final Markdown output. Dataset download, container image pull, weight download, model load, and scoring are excluded and tracked separately.
5. **Failure-rate validity**: Any sweep step or pass with `failed_pages / pages_processed > 1%` (`0.01`) is marked `valid: false` and excluded from headline and cost calculations.
6. **Reported metrics**: Median, min, and max `pages_per_second` across the 3 passes; single-page latency (`pages_in_flight = 1`) median and p95; peak GPU memory (MB); mean CPU and GPU utilization; startup breakdown (`image_pull_seconds`, `weight_download_seconds`, `model_load_seconds`); and `cpu_bound` (`peak_gpu_mem_mb > 0`, `cpu_util_pct >= 80%`, and `gpu_util_pct < 50%`).

## 4. Cost Formulas and Pricing Snapshots

Cost figures are computed from measured speed and startup times via `ocrbench/cost.py`:

```text
cost_per_1k_pages = hourly_price / (pages_per_second * 3,600) * 1,000
job_cost(N)       = hourly_price * (startup_seconds + N / pages_per_second) / 3,600
```

- `hourly_price` includes compute, GPU accelerator (if any), and the 100 GiB boot disk, read from dated price files under `pricing/gcp/<YYYY-MM-DD>.yaml` (current snapshot: `2026-12-02`, reference region `us-central1`, secondary region `southamerica-east1`).
- Reports evaluate all five pricing tiers (`on_demand`, `flex_start`, `spot`, `cud_1y`, `cud_3y`) across every region present in the price file. Canonical baseline comparisons and `plan` cost caps remain anchored to `reference_region: us-central1`, regardless of which failover region executed a cloud test.
- Prices are applied when `./bench report` builds `reports/latest/data.json`, so updating a price file refreshes costs without re-running inference.

## 5. Machine Shapes

Defined in `infra/shapes.yaml`:

| Shape ID | Machine Type | vCPUs | RAM | GPU | Boot Disk | Provisioning Order |
|---|---|---:|---:|---|---|---|
| `cpu16` | `c4-standard-16` | 16 | 60 GiB | None | `hyperdisk-balanced` (100 GiB) | `spot` |
| `l4` | `g2-standard-8` | 8 | 32 GiB | 1x NVIDIA L4 (24 GB) | `pd-balanced` (100 GiB) | `flex_start`, `spot` |
| `rtxpro6000` | `g4-standard-48` | 48 | 180 GiB | 1x NVIDIA RTX PRO 6000 (96 GB) | `hyperdisk-balanced` (100 GiB) | `flex_start`, `spot` |
| `a100_40gb` | `a2-highgpu-1g` | 12 | 85 GiB | 1x NVIDIA A100 (40 GB) | `pd-balanced` (100 GiB) | `flex_start`, `spot` |

- `infra/shapes.yaml` declares verified `zones_by_region` per shape across the multi-region pool (`us-central1`, `us-east1`, `us-east4`, `us-west1`, `us-west4`, `europe-west4`) plus `southamerica-east1` where supported: `cpu16` (`c4-standard-16`) and `rtxpro6000` (`g4-standard-48`) are available across all 7 regions, `l4` (`g2-standard-8`) across the 6 US/EU regions, and `a100_40gb` (`a2-highgpu-1g`) across 5 regions (`us-central1`, `us-east1`, `us-west1`, `us-west4`, `europe-west4`; not offered in `us-east4` or `southamerica-east1`).
- Multi-region failover uses `LocalConfig.regions` (defaulting to the 6 US/EU regions; configurable via `.bench.local.yaml` or `--regions`), sweeping immediate Flex-start across `(region, zone)` candidates, then Spot, then bounded Flex-start wait while rotating preempted or stockout zones.
- Every cloud VM enforces `max_run_duration` (`14400s`) and `instance_termination_action = DELETE`, and self-deletes on script exit.

## 6. Datasets and Output Redistribution Policy

A dataset license covers the dataset compilation and annotations, not necessarily the copyrights of third-party documents collected inside it:

- Aggregate and per-dataset **scores** are published for all public datasets.
- **OmniDocBench** (`v1.6_full`) serves as the main accuracy dataset: scores only, with raw model outputs and page images unpublished (`allow_output_redistribution: false`, `allow_image_redistribution: false`).
- **Raw model outputs** are published **with dataset attribution** when `allow_output_redistribution: true` in `datasets/<id>/dataset.yaml` (`olmocr_bench`, `readoc`, `mdpbench`, `bressay`, plus synthetic `sample` and `probes`).
- **Page images** remain unpublished everywhere for third-party datasets (`allow_image_redistribution: false`); only in-repo synthetic sets (`sample`, `probes`) redistribute images (`true`).

| Dataset | Wave / Kind | Version | Pages | Rendering | Output / Image Redistribution |
|---|---|---|---:|---|---|
| `sample` | 1 (`synthetic`) | `1` | 5 | 150 DPI synthetic PNGs | `true` / `true` (`CC0-1.0`) |
| `probes` | 1 (`probe`) | `1` | 3 | 150 DPI synthetic PNGs | `true` / `true` (`CC0-1.0`) |
| `omnidocbench` | 1 (`public`) | `v1.6_full` | 1,651 | Pre-rendered canonical images (670 PNG + 981 JPG) | `false` / `false` (scores only; research-only notice) |
| `olmocr_bench` | 1 (`public`) | `2025.02` | 1,403 | 200 DPI PNGs via `pdftoppm` | `true` / `false` (outputs with `ODC-BY-1.0` attribution) |
| `readoc` | 1 (`public`) | `0.1` | 1,311 | 200 DPI PNGs via `pdftoppm` (`130` docs, seed `20261202`) | `true` / `false` (outputs with `MIT` card attribution) |
| `mdpbench` | 2 (`public`) | `public_2720` | 2,720 | Pre-rendered canonical images (17 languages) | `true` / `false` (outputs with `Apache-2.0` attribution) |
| `bressay` | 2 (`public`) | `zenodo_11637681` | 1,000 | Pre-rendered canonical handwritten essay PNGs | `true` / `false` (outputs with `CC-BY-4.0` attribution) |
| `portuguese` | 2 (`public`) | `2024_camara_401` | 401 | 200 DPI PNGs via `pdftoppm` (`88` PDFs) | `false` / `false` (scores only; Brazilian open-data PDFs) |

- Private datasets configured via `.bench.local.yaml` store results strictly under `results/private/<dataset>/` (gitignored), never upload archives to GitHub Releases, and never appear in `reports/latest/` or the static site.

## 7. Test Identity, Skip Logic, and Re-Scoring

Each test is uniquely identified by a SHA-256 `test_key` (`ocrbench/identity.py`) computed over canonical JSON:

- **Accuracy**: `kind`, `model`, `weights_revisions`, `image_digest`, `model_settings` (`serving` excluding `pages_in_flight` and `max_pages_in_flight`), `dataset`, `dataset_version`, `manifest_sha256`, `harness_version`.
- **Speed**: `kind`, `model`, `weights_revisions`, `image_digest`, `model_settings` (`serving` excluding `pages_in_flight` and `accuracy_pages_in_flight`), `shape`, `machine_type`, `gpu_type`, `gpu_count`, `speed_set_version`, `speed_set_sha256`, `harness_version`.
- **Probe**: `kind`, `model`, `weights_revisions`, `image_digest`, `model_settings`, `probe_set_version`, `manifest_sha256`, `harness_version`.

Excluded from `test_key`: prices, price date, GCP project ID, region, zone, provisioning model, run date, and scorer version. Cloud results record the actual placement in `execution.region`, `execution.zone`, and bucket markers (`DONE.json` / `FAILED_PERMANENT.json`), while `test_key` remains region-independent so a test completed in any failover region counts as done everywhere.

- **Skip rule**: Tests with an existing validated result (`finished` or `failed_permanent`) matching `test_key` are skipped unless `--force` is passed.
- **Transient vs. permanent failures**: Preemption or a 1st crash/timeout leaves no final result file so the next run retries automatically; a 2nd crash/timeout or runner exit code `2` (`oom`, `unsupported_shape`, `model_error`, `bad_output`) writes a `failed_permanent` result.
- **Input integrity (`manifest_sha256`)**: `ocrbench-runner` recomputes `manifest_sha256` over the exact image bytes read in manifest order; `collect` rejects any result whose `effective_settings`, `weights_resolved`, or `manifest_sha256` disagrees with `identity`.
- **Re-scoring without GPUs**: `./bench score` re-runs pinned scorers over cached or Release-archived raw outputs whenever `scoring` is `null` or `scorer_commit` / `scorer_image_digest` changes.
- **Cross-project duplicate checks**: Duplicate results for the same `test_key` warn if accuracy diverges by `> 1.5` points or median speed diverges by `> 10%`.

## 8. Feature Provenance, Security, and Known Limits

- **Provenance labels**: Every cell in the feature table carries `provenance: "measured"` (computed from scored dataset/log outputs) or `provenance: "declared"` (from `model.yaml` documentation and probe metadata).
- **Single-page-at-a-time processing**: Models process individual page images independently. When multi-page hierarchy datasets join per-page Markdown outputs per document before scoring, cross-page heading levels may be penalized.
- **Untrusted output handling**: Model outputs are treated as untrusted text — Markdown reports wrap examples in dynamic backtick fences (never raw HTML), and the static site generator escapes all text, sanitizes URLs, and enforces `Content-Security-Policy` with `script-src 'self'`.
- **Canonical reporting**: `ocrbench/report/` generates `reports/latest/data.json` strictly from `results/tests/`, manifests, `infra/shapes.yaml`, and the active price file; `report.md`, SVG charts, `README.md` headline rows, and the GitHub Pages site all render from that single JSON file.

## 9. Reproducing Results

```bash
# Run quality checks (ruff, mypy, hermetic pytest, terraform validate)
./bench check

# Run the hermetic local end-to-end sample pipeline (no cloud, no GPU)
./bench run --local

# Inspect pending cloud tests and cost estimate
./bench plan

# Rebuild reports/latest/ (data.json, report.md, SVG charts) and _site/
./bench report --serve
```
