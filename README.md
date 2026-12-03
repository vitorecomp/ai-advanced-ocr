# ai-advanced-ocr

Public, reproducible benchmark of open-weights OCR models on Google Cloud machines, measuring **cost per 1,000 pages**, **sustained throughput (pages/s)**, **accuracy on public datasets**, and **verified capabilities**.

Every page is rendered to an image so all models perform visual OCR under one standardized runner, with immutable container digests, pinned weights, and offline (`--network=none`) evaluation.

<!-- BENCHMARK_HEADLINE_START -->
## Benchmark Headline

_No cloud benchmark results are published in `results/tests/` yet. Run `./bench run --local` for a local end-to-end sample run or `./bench report` once results are collected._
<!-- BENCHMARK_HEADLINE_END -->

---

## Quickstart

### 1. Local Setup and Quality Checks

Requires Python `>= 3.11`:

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
./bench check
```

### 2. Hermetic Local Run (No Cloud / No GPU)

Runs dataset preparation, planning, the deterministic fake OCR model on the 5-page synthetic sample (`datasets/sample/`), scoring, report generation, and static website generation into `.bench_work/local/`:

```bash
./bench run --local
./bench run --local   # second run skips already-completed tests (0 executed)
```

### 3. Cloud Benchmark Pipeline

Optional: copy `.env.example` to `.env` (git-ignored) to store `HF_TOKEN` (for gated models) and default `GCP_PROJECT` / `GCP_REGIONS`. Both `./run_benchmark.sh` and `./bench` auto-load `.env` when present, while shell variables and CLI flags take precedence.

Run the full lifecycle (create/validate Terraform infra, run the benchmark, and destroy infra on exit) with one script (`./run_benchmark.sh --help`), saving all logs automatically to `.bench_work/logs/run_benchmark.log`:

```bash
./run_benchmark.sh --project <PROJECT_ID>               # default: --infra + --bench + --destroy
./run_benchmark.sh --project <PROJECT_ID> --infra       # create or validate infra only
./run_benchmark.sh --project <PROJECT_ID> --bench       # validate infra exists and run benchmark only
./run_benchmark.sh --project <PROJECT_ID> --destroy     # stop VMs, destroy Terraform infra, and verify cleanup
./run_benchmark.sh --verify                             # read-only check that 0 leftover GCP resources remain
```

Start small. The GPU trial starts one L4 and one large-GPU Flex-start VM, waits for their GPU check, deletes them and destroys the infra; the second command runs one CPU model on the five sample pages:

```bash
./run_benchmark.sh --project <PROJECT_ID> --infra --trial --destroy
./run_benchmark.sh --project <PROJECT_ID> --model tesseract --dataset sample --kind accuracy
./run_benchmark.sh --project <PROJECT_ID> --wave 1      # every model on the wave-one datasets
```

Each stage can also run independently via `./bench` (all commands support `--help`):

```bash
./bench init          # configure GCP project, region, quota, and HF secret
./bench infra         # provision Terraform network, bucket, templates, and IAM
./bench prepare       # prepare datasets, verify SHA-256 manifests, upload images
./bench plan          # list pending tests and check spending limit
./bench launch        # start self-deleting Flex-start / Spot VMs
./bench collect       # harvest outputs, verify run_meta, write results/tests/
./bench score         # run pinned official scorers offline in containers
./bench report        # rebuild reports/latest/, README headline table, and _site/
./bench publish       # upload redistributable archives and commit results
```

To preview the static site locally after generating a report:

```bash
./bench report --price-file pricing/gcp/2026-12-02.yaml --serve
```

---

## Repository Layout

```text
ai-advanced-ocr/
├── bench                    CLI entry point
├── run_benchmark.sh         Single-script cloud lifecycle runner (--infra/--bench/--destroy)
├── ocrbench/                Core planner, identity/cost math, runner, cloud, scoring, report, site
├── models/<name>/           Model manifests (model.yaml), Containerfiles, and adapters
├── datasets/<name>/         Dataset manifests, SHA-256 checksums, prepare scripts, speed_set.yaml
├── scorers/<name>/          Pinned official dataset scorers and Containerfiles
├── pricing/gcp/             Dated GCP compute, GPU, and boot-disk price snapshots
├── infra/                   Terraform infrastructure, machine shapes, startup runner, trial script
├── results/                 Versioned test result JSONs and run ledgers (private/ gitignored)
├── reports/latest/          Canonical data.json, Markdown report, and SVG charts
├── site/                    Static GitHub Pages HTML/CSS/JS assets
├── docs/                    Design contracts, kickoff verification notes, and methodology
├── tests/                   Hermetic unit and end-to-end tests
└── .github/workflows/       CI checks, container image builds, and GitHub Pages deploy
```

---

## Documentation

- [Benchmark Design & Contracts](docs/design.md)
- [Benchmark Methodology](docs/methodology.md)
- [Pinned Model List & Verification](docs/kickoff/models.md)
- [Dataset & Scorer Verification](docs/kickoff/datasets.md)
- [GCP Pricing & Provisioning Verification](docs/kickoff/gcp.md)
- [Docling Local Batch Processor Guide](models/docling/README.md)
- [Docling Cloud Eventarc Processor Guide](models/docling/cloud-run/README.md)

---

## License

Licensed under the [Apache License 2.0](LICENSE).
