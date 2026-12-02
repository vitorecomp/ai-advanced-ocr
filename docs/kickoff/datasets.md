# Dataset & Scorer Kickoff Verification

Every external fact below cites its primary source URL and carries an explicit verification label per swarm Rule 5: **confirmed at source** (verified directly in the dataset card, repository code, license file, paper, or portal terms) or **not confirmed** (not verified directly from primary source).

---

## 1. Benchmark Decisions Recorded

- **OmniDocBench pin:** Version **`v1.6`** (`v1.6_full`), dataset pinned to Hugging Face commit `aa1ee96d106dbe53d0ae59474d75c6e6d9b53fec`, official scorer pinned to `https://github.com/opendatalab/OmniDocBench` commit `3b9b0bb6c778fff2a28c9123e2616443f1888296`.
- **Hierarchy set:** **READoc** (`lazyc/READoc` + `icip-cas/READoc`), using a fixed stratified sample of **130 documents (1,311 pages)** drawn with seed `20261202` (`55` from `READoc-arXiv`, `811` pages; `75` from `READoc-GitHub`, `500` pages).
- **PDF rendering resolution:** Every dataset starting from PDFs (**olmOCR-bench**, **READoc**, and the **Portuguese set**) is rendered to PNG images at a fixed **200 DPI** (`pdftoppm -png -r 200`) so all models perform visual OCR at one consistent resolution.

---

## 2. Output & Image Redistribution Policy

A dataset's stated license covers the **dataset packaging and annotations**, not necessarily the copyright of the third-party documents collected inside it (for example, `ODC-BY-1.0` covers the database and not its contents, and a Hugging Face `mit` or `apache-2.0` card does not relicense third-party arXiv papers, textbooks, or web PDFs).

Accordingly, **publishing raw model outputs or page images for any third-party dataset requires explicit project policy decisions.** Aggregate and per-dataset accuracy/speed **scores** are published for all datasets. **OmniDocBench** stays the primary accuracy benchmark with **scores only** (`false / false`). Raw model outputs are published **with dataset attribution** (`allow_output_redistribution: true`) for **olmOCR-bench**, **READoc**, **MDPBench**, and **BRESSAY**, while page images stay unpublished across every third-party dataset (`allow_image_redistribution: false`). Only our synthetic in-repo sets (`datasets/sample/` and `datasets/probes/`) redistribute both outputs and images (`true / true`, `CC0-1.0`).

| Dataset | Wave | Source of Pages | Dataset License (Scope) | Publish Scores? | Configured Policy (`allow_output_redistribution` / `allow_image_redistribution`) |
|---|---|---|---|---|---|
| **datasets/sample** | 1 (synthetic) | Synthetic pages generated in-repo | `CC0-1.0` (`confirmed at source`) | Yes | **`true` / `true`** |
| **datasets/probes** | 1 (probe) | Synthetic probe pages generated in-repo | `CC0-1.0` (`confirmed at source`) | Yes | **`true` / `true`** |
| **OmniDocBench (`v1.6`)** | 1 | Public web PDFs & community contributions (academic papers, textbooks, newspapers, notes, reports, etc.) (`confirmed at source`) | No SPDX license; research-only, non-commercial notice (`confirmed at source`) | Yes | **`false` / `false`** (main accuracy benchmark: scores only; research-only notice) |
| **olmOCR-bench** | 1 | arXiv (`522`), Internet Archive (`98`), Library of Congress (`98`), internal PDF crawl (`685`) (`confirmed at source`) | `ODC-BY-1.0` covers database + AI2 Responsible Use Guidelines; does not settle rights in underlying crawled PDFs (`confirmed at source`) | Yes | **`true` / `false`** (raw outputs published with attribution; page images unpublished) |
| **READoc** *(hierarchy set)* | 1 | arXiv PDFs (`1,009`) and GitHub repository PDFs (`1,224`) (`confirmed at source`) | HF card states `MIT` (`confirmed at source`); GitHub repo has no `LICENSE` file; HF card does not relicense underlying arXiv/GitHub PDFs (`confirmed at source`) | Yes | **`true` / `false`** (raw outputs published with attribution; page images unpublished) |
| **OpenDataLoader-Bench** *(not selected)* | — | Upstage DP-Bench (`200` PDFs) (`confirmed at source`) | `Apache-2.0` code; `DP-Bench` GT `MIT` (`confirmed at source`); underlying PDF provenance not independently audited | Yes | **`false` / `false`** (not used) |
| **MDPBench** *(public split)* | 2 | Multilingual web/academic/book digital & photographed pages (`confirmed at source`) | HF card states `Apache-2.0`; GitHub repo `MIT` (`confirmed at source`); underlying document copyrights remain with original authors | Yes | **`true` / `false`** (raw outputs published with attribution; page images unpublished) |
| **BRESSAY** | 2 | Handwritten Brazilian student essays collected from multiple online platforms (`confirmed at source`) | Zenodo record states `CC BY 4.0` (`confirmed at source`; embedded README notes non-commercial research and teaching) | Yes | **`true` / `false`** (raw outputs published with attribution; page images unpublished) |
| **Portuguese set** *(wave 2, custom)* | 2 | Câmara dos Deputados born-digital legislative PDFs (`88` docs, `401` pages) (`confirmed at source`) | Brazilian Federal Public Domain / Open Data (`dadosabertos.camara.leg.br`, `confirmed at source`) | Yes | **`false` / `false`** (scores only until output publication is approved) |

---

## 3. OmniDocBench (Wave 1)

- **Pinned version:** **`v1.6`** (`v1.6_full` in the leaderboard caption, `version = "1.6.0"` in `pyproject.toml`, `confirmed at source` at `https://github.com/opendatalab/OmniDocBench/blob/main/pyproject.toml` and `https://github.com/opendatalab/OmniDocBench/blob/main/README.md`). Note: the 2026-04-30 README update mentions `v1.7` ("added the Qianfan-OCR leaderboard, and supported skills-based evaluation"), while the dataset itself remains the 1,651-page `v1.6` release (`skills/SKILL.md` line 66, `confirmed at source`).
- **Page count:** **1,651 pages** (`confirmed at source` in `https://huggingface.co/datasets/opendatalab/OmniDocBench/raw/main/README.md` and `https://huggingface.co/api/datasets/opendatalab/OmniDocBench`: `670` `.png` + `981` `.jpg` images under `images/`).
- **Page provenance & license:**
  - **Provenance:** PDFs collected from public online channels and community contributions (`confirmed at source` in Copyright Statement).
  - **Dataset license:** No SPDX open-source license (`cardData: {}` at `https://huggingface.co/api/datasets/opendatalab/OmniDocBench`). The Copyright Statement (`https://huggingface.co/datasets/opendatalab/OmniDocBench/raw/main/README.md`) states: *"The dataset is for research purposes only and not for commercial use."* (`confirmed at source`).
  - **Scorer code license:** **Apache License 2.0** (`https://github.com/opendatalab/OmniDocBench/blob/main/LICENSE`, `confirmed at source`).
  - **Output publication:** Scores may be published; raw outputs and images stay private (`allow_output_redistribution: false`, `allow_image_redistribution: false`). Publishing outputs is the user's decision, and OmniDocBench carries a research-only non-commercial restriction.
- **How to download:** From Hugging Face (`opendatalab/OmniDocBench`, pinned commit `aa1ee96d106dbe53d0ae59474d75c6e6d9b53fec`) or OpenDataLab (`https://opendatalab.com/OpenDataLab/OmniDocBench`). The HF repo provides `OmniDocBench.json`, `with_mask.json`, and `images/` (1,651 page images) (`confirmed at source`).
- **Ground-truth format:** `OmniDocBench.json` is a JSON list of per-page objects (`confirmed at source` in `https://huggingface.co/datasets/opendatalab/OmniDocBench/raw/main/README.md`). Each object has:
  - `layout_dets`: list of block annotations (`category_type` across 28 block classes, 8-coordinate `poly`, `ignore`, `order`, `anno_id`, optional `text`, `latex`, `html`, `attribute`, `line_with_spans`, `merge_list`);
  - `page_info`: `page_no`, `height`, `width`, `image_path`, `page_attribute` (`data_source`, `language`, `layout`, `watermark`, `fuzzy_scan`, `colorful_backgroud`);
  - `extra`: `relation` entries (`parent_son`, `truncated`).
- **Official scorer repo and commit to pin:**
  - Repo: `https://github.com/opendatalab/OmniDocBench` (`confirmed at source`).
  - Commit to pin: `3b9b0bb6c778fff2a28c9123e2616443f1888296` (2026-11-30, `main` HEAD) (`confirmed at source`).
- **Scorer dependencies (`pyproject.toml` and `README.md`, `confirmed at source`):**
  - **Python:** `>=3.10,<3.12` (verified on `3.10.x`).
  - **Python packages:** `apted==1.0.3`, `beautifulsoup4==4.11.1`, `evaluate==0.4.3`, `func-timeout==4.3.5`, `Levenshtein==0.25.1`, `loguru==0.7.2`, `lxml==4.9.1`, `matplotlib==3.7.5`, `nltk==3.9.1`, `numpy==1.24.4`, `pandas==2.0.3`, `Pillow==10.4.0`, `pylatexenc==2.10`, `PyYAML==6.0.2`, `scipy==1.10.1`, `tabulate==0.9.0`, `tqdm==4.67.1`.
  - **Runtime cache:** Writable Hugging Face cache (`HF_HOME`) or pre-cached `evaluate` modules `["bleu", "meteor"]` (`pyproject.toml` lines 42–44) and NLTK `wordnet` / `omw-1.4` for offline execution.
  - **System dependencies (for `CDM`):** Linux with **Ghostscript** (`9.55.0`), **ImageMagick 7.x** (`7.1.1-47` with PDF read/write enabled in `policy.xml`), and **TeX Live** (`pdflatex`, `kpsewhich`, plus CJK packages `CJK.sty` and `c70gkai.fd`); optional `latexmlc` for LaTeX-to-HTML table conversion. Node.js and KaTeX are **not** required in `v1.6` (replaced with Python in `src/metrics/cdm/`, `README.md` line 80).
- **Overall score formula (`confirmed at source` in `README.md` line 527, `tools/generate_result_tables.ipynb`, and `src/runtime/eval_report.py` line 131):**
  $$\text{Overall} = \frac{(1 - \text{Text Edit Distance}) \times 100 + \text{Table TEDS} + \text{Formula CDM}}{3}$$
  where `Text Edit Distance` is `text_block.all.Edit_dist.ALL_page_avg` (in `[0, 1]`), `Formula CDM` is `display_formula.page.CDM.ALL * 100`, and `Table TEDS` is `table.page.TEDS.ALL * 100`.
- **Input used by published scores (`confirmed at source` in `tools/model_infer/`):**
  - VLM and OCR inference scripts (`MinerU2.5_img2md.py`, `PaddleOCR_img2md.py`, `GLMOCR_img2md.py`, `HunYuanOCR_img2md.py`, `DeepSeek_OCR.py`, `DotsOCR_img2md.py`, `FireRed_OCR_img2md.py`, `Qwen3-VL-235B_img2md.py`, `Dolphin_img2md.py`, `Nanonets_ocr_img2md.py`, `OCRverse_img2md.py`) read the **1,651 page images** (`images/*.png`, `*.jpg`) directly.
  - PDF-only pipeline scripts (`docling_img2md.py`, `Pix2text_img2md.py`) take `.pdf` files; `tools/image_to_pdf.py` wraps each page image into a single-page image-only PDF (no embedded text) when needed. Passing the canonical `images/` maintains parity with published scores while ensuring visual-only OCR.

---

## 4. olmOCR-bench (Wave 1)

- **Page and check counts:**
  - **1,403 single-page PDFs** across 7 splits (`confirmed at source` at `https://huggingface.co/api/datasets/allenai/olmOCR-bench`, commit `54a96a6fb6a2bd3b297e59869491db4d3625b711`).
  - **7,019 unit-test checks** in the 7 `.jsonl` files at commit `54a96a6fb6a2bd3b297e59869491db4d3625b711` (`0` rejected, all `7,019` active; `confirmed at source` directly from the `.jsonl` files). The dataset card Tables 1 & 2 (`https://huggingface.co/datasets/allenai/olmOCR-bench/raw/main/README.md`) list **7,010** (`headers_footers`: 753 vs 760 actual rows; `table_tests`: 1,020 vs 1,022 actual rows).
  - Split counts (PDFs / actual JSONL checks): `arxiv_math` (522 / 2,927), `headers_footers` (266 / 760), `long_tiny_text` (62 / 442), `multi_column` (231 / 884), `old_scans` (98 / 526), `old_scans_math` (36 / 458), `table_tests` (188 / 1,022). In addition, `benchmark.py` auto-generates 1,403 `BaselineTest` checks (non-empty/non-repeating output per PDF) unless `--skip_baseline` is passed (`confirmed at source` in `olmocr/bench/benchmark.py` lines 241–244).
- **Page provenance & license:**
  - **Provenance:** arXiv (`522` PDFs), Internet Archive (`98` PDFs across `old_scans_math` and `long_tiny_text`), Library of Congress (`98` PDFs in `old_scans`), and AI2's internal crawled PDF repository (`685` PDFs across `table_tests`, `headers_footers`, and `multi_column`) (`confirmed at source` in HF README Table 2).
  - **Dataset license:** **`ODC-BY-1.0`** (`license: odc-by` in `https://huggingface.co/datasets/allenai/olmOCR-bench/raw/main/README.md`, with AI2 Responsible Use Guidelines at `https://allenai.org/responsible-use`, `confirmed at source`). `ODC-BY-1.0` covers the benchmark database and annotations, not the underlying copyrights of the third-party documents crawled into the dataset.
  - **Scorer code license (`allenai/olmocr`):** **Apache License 2.0** (`https://github.com/allenai/olmocr/blob/main/LICENSE`, `confirmed at source`).
  - **Output publication:** Scores and raw model outputs are published with dataset attribution (`allow_output_redistribution: true`); page images stay unpublished (`allow_image_redistribution: false`).
- **How outputs of a third-party model are scored (`confirmed at source` in `https://github.com/allenai/olmocr/blob/main/olmocr/bench/benchmark.py` and `olmocr/bench/tests.py`):**
  - Run `python -m olmocr.bench.benchmark --dir <bench_dir>`.
  - `<bench_dir>` holds the 7 `*.jsonl` files, `pdfs/<split>/<stem>.pdf`, and one candidate subfolder `<bench_dir>/<model_name>/` containing `<split>/<stem>_pg<page>_repeat<repeat>.md` (matched by `^{re.escape(md_base)}_pg\d+_repeat\d+\.md$`).
  - Checks cover `present`, `absent`, `order`, `table` (Markdown or HTML; rowspan/colspan requires HTML), `math` (rendered via KaTeX in headless Chromium with Playwright), plus `BaselineTest`.
  - Overall score is the unweighted mean of the per-JSONL pass rates (including `baseline`, i.e. 8 categories, unless `--skip_baseline` is set; `benchmark.py` lines 380–388).
  - Scorer dependencies (`pyproject.toml` `[bench]` + base deps): `fuzzysearch`, `rapidfuzz`, `sequence_align`, `syntok`, `playwright` + Chromium, `lxml`, `wordfreq`, `pypdf`, `ftfy`, `bleach`, `markdown2`, `markdownify`, and bundled `olmocr/bench/katex/*`.
- **Commit to pin:**
  - Repo: `https://github.com/allenai/olmocr`
  - Commit: `f7cfe4c22098b154c76b6ec950d1c0a464eecf8d` (2026-03-25, `main` HEAD) (`confirmed at source`).
- **Rendering resolution (`confirmed at source` in `olmocr/data/renderpdf.py` and `olmocr/bench/runners/`):**
  - The dataset distributes PDFs (`bench_data/pdfs/`), not pre-rendered images.
  - Upstream runners vary: `olmocr/pipeline.py` and `run_olmocr_pipeline.py` use `target_longest_image_dim = 1288` px (~110 DPI on A4); `run_chatgpt.py`, `run_claude.py`, `run_gemini.py` use `2048` px; `run_transformers.py`, `run_server.py`, `run_rolmocr.py`, `run_gotocr.py`, `run_nanonetsocr.py` use `1024` px; `run_dotsocr.py` uses `dpi = 200`; `run_nanonetsocr_2.py` uses `target_shortest_dim = 2048` px.
  - **Decision:** Render all 1,403 PDFs during `prepare` at a fixed **200 DPI** (`pdftoppm -png -r 200`), matching READoc and the Portuguese set.

---

## 5. Hierarchy Set (Wave 1): READoc vs OpenDataLoader-Bench

| Aspect | READoc *(Selected)* | OpenDataLoader-Bench |
|---|---|---|
| **Source / Repo** | GitHub `https://github.com/icip-cas/READoc` (`afa047715184ac319046ce0230a6109cd270e6fc`); HF `https://huggingface.co/datasets/lazyc/READoc` (`782bf954e4d9a31ae2bcfe14ff59f1f4b2467592`) (`confirmed at source`) | GitHub `https://github.com/opendataloader-project/opendataloader-bench` (`7af1d8f4d0c09f51ea1a5c6ba5f66e993286d109`) (`confirmed at source`) |
| **Carries heading levels in GT?** | **Yes.** Ground-truth `.md` files contain multi-level `#`, `##`, `###`, `####`, `######` headings (`confirmed at source` in `READoc/data/{arxiv,github}/markdown/`). | **No.** `ground-truth/reference.json` (from Upstage DP-Bench) contains only `Heading1` (`194` instances across `107` of `200` docs; `0` `Heading2+`); `generate_groundtruth_markdown.py` emits only `#` (`193` `#` headings, zero `##+` across all 200 `.md` files) (`confirmed at source`). |
| **Size** | **2,233 multi-page PDFs** (`1,009` arXiv avg `11.67` pages/doc + `1,224` GitHub avg `6.54` pages/doc) (`confirmed at source` in `https://arxiv.org/html/2409.05137v1` and HF file tree). | **200 single-page PDFs** (`200` pages total in `reference.json` / `pdfs/`) (`confirmed at source`). |
| **Page provenance & license** | Pages sourced from arXiv and GitHub (`confirmed at source`). HF card states **`MIT`** (`confirmed at source`); GitHub repo lacks a `LICENSE` file (`confirmed at source`). HF `MIT` card does not relicense underlying arXiv/GitHub PDFs. | Ground truth derived from Upstage `DP-Bench` (`MIT` in `THIRD_PARTY_NOTICES.md`); repo code is **`Apache-2.0`** (`confirmed at source`). |
| **Heading metric** | `HeadEvaluate`: `concated` metrics + **`logical.teds` (`calc_head_teds`)**, building a nested heading tree from `#`..`######` depths and computing APTED tree edit distance similarity (`confirmed at source` in `src/evaluation/utils.py` lines 300–333). | `MHS` / `MHS-S` (`src/evaluator_heading_level.py`): discards `#` depth and builds a **flat** section tree treating all heading levels as equivalent (`confirmed at source`). |
| **Output publication** | Scores and raw outputs published with attribution (`allow_output_redistribution: true`, `allow_image_redistribution: false`). | Scores may be published; `allow_output_redistribution: false` / `allow_image_redistribution: false` by default. |

- **Decision: READoc is selected as the hierarchy set.** OpenDataLoader-Bench's ground truth contains only level-1 headings (`Heading1`), and its `MHS` evaluator ignores heading depth. Only **READoc** carries multi-level heading hierarchies (`#`..`######`) and a nested tree-edit-distance metric (`calc_head_teds`) over multi-page documents. READoc's scorer depends on `pandoc`, `scipy`, `numpy`, `nltk`, `apted`, `Levenshtein`, `lxml`, `bs4`, `pymupdf`, and `Pillow` (`READoc/requirements.txt`, `confirmed at source`).
- **Fixed READoc sample (verified against `arxiv.zip` and `github.zip` at commit `782bf954e4d9a31ae2bcfe14ff59f1f4b2467592`, `confirmed at source`):**
  - **Sampling rule & seed:** Sort the `.pdf` entries lexicographically within each subset (`1,009` in `arxiv.zip`, `1,224` in `github.zip`) and draw without replacement using Python `random.Random(20261202).sample(sorted(pdfs), k)`.
  - **Counts (`pdfinfo`-verified):** **`55` `READoc-arXiv` documents (`811` pages)** + **`75` `READoc-GitHub` documents (`500` pages)** = **`130` multi-page documents (`1,311` pages total)**, with `0` missing ground-truth `.md` files (`missing_gt = 0`). Rendered at **200 DPI**; per-page model Markdown outputs are joined per document in `page_index` order before scoring.

---

## 6. MDPBench (Wave 2)

- **Source:** Repo `https://github.com/Yuliang-Liu/MultimodalOCR` (`MDPBench/`, commit `5770b5c93855027207b3d6511f11d108853a18c3`, `confirmed at source`); Dataset `https://huggingface.co/datasets/Delores-Lin/MDPBench` (commit `252df132fe1b418dbd5830515ef4b5a06fa7164f`, `confirmed at source`).
- **Page provenance & license:**
  - **Provenance:** Multilingual digital and photographed pages collected across academic papers, books, and other real-world document categories (`confirmed at source` in HF file tree and README).
  - **License:** HF dataset card states **`Apache-2.0`** (`confirmed at source`); GitHub code repo `LICENSE.txt` is **`MIT`** (`confirmed at source`). Dataset card licensing covers the benchmark annotations/compilation rather than independently settling third-party source document copyrights.
  - **Output publication:** Scores and raw model outputs are published with dataset attribution (`allow_output_redistribution: true`, `allow_image_redistribution: false`).
- **Languages & total size:**
  - **3,400 images total** across public (`2,720` images) and unreleased private (`680` images) splits (`confirmed at source` in HF README).
  - **17 languages** (`160` public images each = `2,720` public images; `confirmed at source` in `https://huggingface.co/api/datasets/Delores-Lin/MDPBench` and Main Results table):
    - **9 Latin-script:** `de`, `en`, `es`, `fr`, `id`, `it`, `nl` (Dutch — omitted in abstract prose, present in HF tags, table, and files), `pt`, `vi`.
    - **8 Non-Latin:** `ar`, `hi`, `jp`, `ko`, `ru`, `th`, `zh`, `zh-CHT`.
- **Portuguese pages:** **160 images** in the public split (`MDPBench_img_public/pt_*`), comprising **40 unique digital base pages** and **120 photographed variations** (3 capture conditions per base page) (`confirmed at source`). Any Portuguese pages in the 680-image private split are unreleased.

---

## 7. BRESSAY (Wave 2)

- **How access works:** **Open direct download without any access request or registration** (`confirmed at source` at `https://zenodo.org/api/records/11637681`, `access_right: "open"`, concept DOI `https://doi.org/10.5281/zenodo.11637680`, version DOI `https://doi.org/10.5281/zenodo.11637681`).
  - `bressay.zip` (`1,496,017,418` bytes, MD5 `e4a4093304efff8322b605c8b79aa957`) downloads directly via `HTTP 200 OK` from `https://zenodo.org/api/records/11637681/files/bressay.zip/content` (`confirmed at source`), containing `1,000` full-page PNGs and `.txt` transcriptions (`data/pages/`), `4,214` paragraphs, `30,090` lines, and `sets/{training,validation,test}.txt`.
- **Page provenance & license:**
  - **Provenance:** Scanned handwritten Brazilian Portuguese student essays sourced from multiple online platforms (`confirmed at source` in Zenodo record description).
  - **License & terms:** Zenodo record specifies **`CC BY 4.0`** (`confirmed at source`), which grants reuse, adaptation, and redistribution with attribution for the dataset compilation (underlying essay images come from multiple online platforms).
  - **Output publication:** Scores and raw model outputs are published with dataset attribution (`allow_output_redistribution: true`, `allow_image_redistribution: false`).

---

## 8. Candidate Public Sources for the Portuguese Set (Wave 2)

Target: 300–500 pages of **born-digital Portuguese PDFs** rendered at **200 DPI**, using each PDF's embedded text as ground truth, strongly preferring **single-column** documents so PDF text-extraction order matches natural reading order.

| Candidate Source | Layout & Content | Source URL | Reuse / License Terms (Label) | Suitability |
|---|---|---|---|---|
| **Câmara dos Deputados — Dados Abertos (`urlInteiroTeor` of Proposições)** | Predominantly **single-column** born-digital legislative PDFs (bills, reports, committee opinions) via REST API | `https://dadosabertos.camara.leg.br/` & `https://dadosabertos.camara.leg.br/api/v2/proposicoes` | Free access, no registration/token required, open reuse/redistribution of official legislative data with attribution (`confirmed at source` on portal; Brazilian Copyright Law Lei 9.610/1998 Art. 8 IV exemption of official acts: `not confirmed` directly because `planalto.gov.br` reset connections) | **Recommended primary source** (single-column, open public legislative acts) |
| **Senado Federal — Dados Abertos / Portal** | **Single-column** legislative proposals, committee reports (`matérias`), and open-data PDFs | `https://www12.senado.leg.br/dados-abertos/sobre` & `https://www12.senado.leg.br/institucional/documentos/politica-de-uso-do-portal-do-senado-federal` | Open data *"disponibilizados sob licença que permita livre uso por qualquer pessoa... exigindo-se, no máximo, citar sua proveniência"* (`dados-abertos/sobre`); Portal Policy allows reuse *"desde que seja citada a fonte e para fins lícitos"* (`confirmed at source`) | **Recommended primary source** (single-column, attribution required) |
| **SciELO Brasil (`CC BY` subset)** | Mixed **single-column and double-column** born-digital academic articles in Brazilian Portuguese | `https://www.scielo.org/en/about-scielo/open-access-statement/` | **CC BY** is the mandatory indexing standard since 2015 (`CC BY 4.0` permits sharing, adaptation, and commercial use with attribution); pre-2015 journals may hold older CC variants (`confirmed at source`) | **Suitable** when filtered to single-column journals with verified `CC-BY` article metadata |
| **Imprensa Nacional / Diário Oficial da União (`gov.br` / INLabs)** | Predominantly **multi-column** (2–3 column) born-digital gazettes; INLabs offers XML + PDF | `https://www.gov.br/imprensanacional/pt-br`, `https://www.gov.br/pt-br/termos-de-uso`, `https://inlabs.in.gov.br/acessar.php` | Portal footer states **CC BY-ND 3.0 Unported** (*Atribuição-SemDerivações*, prohibiting derivative works) (`confirmed at source`); INLabs requires registration (`confirmed at source`). Multi-column layout also yields unreliable PDF text-extraction reading order. | **Not recommended** as primary source (multi-column layout + portal `CC BY-ND 3.0`) |
| **Repositório do Conhecimento do Ipea (`repositorio.ipea.gov.br`)** | **Single-column** born-digital public-policy technical notes and reports | `https://repositorio.ipea.gov.br/home` | Individual items carry item-level terms; exact item licenses across the repository are `not confirmed` at source (search summaries indicate non-commercial / no-derivatives restrictions on some items) | **Use only if** item metadata explicitly carries `CC BY` |

By default, `allow_output_redistribution: false` and `allow_image_redistribution: false` apply to the Portuguese set until the user approves source selection and output publication.
