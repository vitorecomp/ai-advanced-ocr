# Pinned Model List (Kickoff Deliverable 1)

This document pins the 14 models for wave one of the OCR benchmark, starting from the 14 provisional candidates and checking each against its upstream model card, repository, license file, and the live [OmniDocBench](https://github.com/opendatalab/OmniDocBench) (`v1.6_full` / `v1.5`) and [olmOCR-bench](https://github.com/allenai/olmocr/blob/main/olmocr/bench/README.md) leaderboards.

Every external fact below carries its source URL and one of two labels per rule 5:
- **confirmed at source**: read directly on the model card, repository README, license file, or official documentation.
- **not confirmed**: not stated directly by the upstream source (for example, GPU memory estimates derived from parameter count and dtype when the authors do not publish a minimum VRAM number).

---

## 1. Summary Table (14 Pinned Models)

| # | Model ID | Name & Version | Kind | Order | Weights / Package Pin | License (Commercial Use) | Size / Min GPU Mem | Boxes |
|---|---|---|---|---|---|---|---|---|
| 1 | `docling` | Docling `2.155.0` | `pipeline` | First four | `docling==2.155.0`; `docling-project/docling-layout-heron@8f39ad3c0b4c` | MIT code / Apache-2.0 layout (`yes`) | 42.9M layout + RapidOCR/TableFormer; CPU or GPU (`cpu16`, `l4`, `large`) | Yes (JSON) |
| 2 | `paddleocr-vl` | PaddleOCR-VL (`0.9B`) | `ocr_vlm` | First four | `PaddlePaddle/PaddleOCR-VL@dae299658439`; `paddleocr>=3.4.0` | Apache-2.0 (`yes`) | 0.96B params (~1.9 GB BF16); `l4` (24 GB) — exact min VRAM not confirmed at source | Yes (JSON) |
| 3 | `tesseract` | Tesseract OCR `5.5.5` | `cpu_classic` | First four | `tesseract==5.5.5`; `tesseract-ocr/tessdata_fast@874164186573` | Apache-2.0 (`yes`) | CPU-only (`cpu16`) | Yes (TSV/hOCR) |
| 4 | `qwen3.5-9b` | Qwen3.5-9B | `general_vlm` | First four | `Qwen/Qwen3.5-9B@c20223623576` | Apache-2.0 (`yes`) | 9.65B params (~19.3 GB BF16); `l4` (24 GB, capped context) / `large` — min VRAM not confirmed at source | Optional (prompted) |
| 5 | `mineru2.5-pro` | MinerU2.5-Pro (`2605-1.2B`) | `ocr_vlm` | Wave one | `opendatalab/MinerU2.5-Pro-2605-1.2B@08aaea840498` | Apache-2.0 (`yes`) | 1.16B params (~2.3 GB BF16); `l4` (24 GB) — min VRAM not confirmed at source | Yes (JSON) |
| 6 | `dots.mocr` | dots.mocr (`3B`) | `ocr_vlm` | Wave one | `dots-studio/dots.mocr@7c53434cd403` | MIT (`yes`) | 3.04B params (~6.1 GB BF16); `l4` (24 GB) — min VRAM not confirmed at source | Yes (JSON) |
| 7 | `deepseek-ocr-2` | DeepSeek-OCR 2 (`3B`) | `ocr_vlm` | Wave one | `deepseek-ai/DeepSeek-OCR-2@aaa02f381194` | Apache-2.0 (`yes`) | 3.39B params (~6.8 GB BF16); `l4` (24 GB) — min VRAM not confirmed at source | Yes (`<\|grounding\|>`) |
| 8 | `olmocr-2` | olmOCR 2 (`7B-1025-FP8`) | `ocr_vlm` | Wave one | `allenai/olmOCR-2-7B-1025-FP8@40bd7202494b`; `olmocr>=0.4.0` | Apache-2.0 (`yes`) | 8.29B params (FP8+BF16 ~10 GB); `>=12 GB` VRAM confirmed at source (`l4`, `large`) | No |
| 9 | `granite-docling-v2-2b` | Granite Docling V2 2B | `ocr_vlm` | Wave one | `ibm-granite/granite-docling-v2-2b@1a542535d21b` | Apache-2.0 (`yes`) | 2.68B stored / 2.2B model (~6 GB BF16 confirmed in card); `l4` (24 GB) | Yes (DocLang) |
| 10 | `chandra-2` | Chandra 2 (`chandra-ocr-2`) | `ocr_vlm` | Wave one | `datalab-to/chandra-ocr-2@af93b47dba1b`; `chandra-ocr==0.3.0` | Apache-2.0 code / Modified OpenRAIL-M weights (`restricted`: <=$2M rev/funding, no competing API) | 5.30B params (~10.6 GB BF16); `l4` (24 GB) — min VRAM not confirmed at source | Yes (JSON chunks) |
| 11 | `pp-structurev3` | PP-StructureV3 (`PaddleOCR 3.7.0`) | `pipeline` | Wave one | `paddleocr==3.7.0` | Apache-2.0 (`yes`) | Modular CPU/GPU pipeline; `cpu16`, `l4`, `large` | Yes (JSON) |
| 12 | `marker` | Marker `2.2.0` (`Surya 2.5` + `Indra`) | `pipeline` | Wave one | `marker-pdf==2.2.0`; `datalab-to/surya-ocr-2.5@00c843e9cae4`; `datalab-to/indra-ocr@a04fa100e778` | Apache-2.0 code / Modified OpenRAIL-M weights (`restricted`: <=$5M rev/funding) | Surya 2.5 0.69B (~1.4 GB BF16) + Indra 1.25M ONNX; `cpu16` (`fast`), `l4` (`balanced`/`vllm`) | Yes (JSON chunks) |
| 13 | `pp-ocrv6` | PP-OCRv6 (`medium`, `PaddleOCR 3.7.0`) | `cpu_classic` | Wave one | `paddleocr==3.7.0` (`PP-OCRv6_medium_det` + `PP-OCRv6_medium_rec`) | Apache-2.0 (`yes`) | 34.5M params (59.4 MB det + 73.3 MB rec); CPU-only (`cpu16`) | Yes (polygons) |
| 14 | `gemma-4-12b` | Gemma 4 12B Unified (`it`) | `general_vlm` | Wave one | `google/gemma-4-12B-it@43c9d014b231` | Apache-2.0 (`yes`, ungated) | 11.96B params (~23.9 GB BF16); `large` (40/96 GB) — min VRAM not confirmed at source | Optional (prompted) |

Kind coverage across all four model kinds: `ocr_vlm` (7), `pipeline` (3), `cpu_classic` (2), `general_vlm` (2) — 14 models total.

---

## 2. Changes from the Provisional Candidate List

| Provisional Entry | Final Pinned Entry | Why Replaced / Updated |
|---|---|---|
| `Qwen3-VL or Gemma 3, one mid-size variant` (First four) | **`Qwen3.5-9B`** | `Qwen3.5-9B` (Apache-2.0, ungated) is Qwen's newer multimodal generation and explicitly states on its [model card](https://huggingface.co/Qwen/Qwen3.5-9B) that it outperforms `Qwen3-VL` models, scoring **87.7** on OmniDocBench 1.5 (beating `Qwen3-VL-30B-A3B` at 86.8). It also gives the First Four a second model with a published OmniDocBench overall score. |
| `The other of Qwen3-VL and Gemma 3` (Wave one) | **`Gemma 4 12B Unified`** | `Gemma 4` (`google/gemma-4-12B-it`) supersedes `Gemma 3` with an **Apache-2.0** ungated license (removing Gemma 3's custom Gemma Terms of Use and manual HF gate) and halves OmniDocBench 1.5 average edit distance (**0.164** vs Gemma 3 27B's **0.365**, [model card](https://huggingface.co/google/gemma-4-12B-it)). |
| `MinerU 2.5` (`AGPL 3.0`) | **`MinerU2.5-Pro`** (`2605-1.2B`) | Same 1.2B architecture (`1.16B` params), relicensed to **Apache-2.0** (from AGPL 3.0), and rises from **93.04** to **95.75** on OmniDocBench `v1.6_full` ([OmniDocBench](https://github.com/opendatalab/OmniDocBench)). |
| `dots.ocr` | **`dots.mocr`** | Direct March 2026 successor from `rednote-hilab` / `dots-studio`: carries a clean **MIT** `LICENSE` (without `dots.ocr`'s custom `dots.ocr LICENSE AGREEMENT` addendum), adds native vLLM support (`>=0.11.0`), and improves olmOCR-bench from **79.1** to **83.9±0.9** ([model card](https://huggingface.co/dots-studio/dots.mocr)). |
| `DeepSeek-OCR` | **`DeepSeek-OCR 2`** | January 2026 successor (`deepseek-ai/DeepSeek-OCR-2`, Apache-2.0) scoring **90.25** on OmniDocBench `v1.6_full` and **89.17** on `v1.5` (vs **87.01** on `v1.5` for `DeepSeek-OCR`, [OmniDocBench v1_5](https://github.com/opendatalab/OmniDocBench/tree/v1_5)). |
| `Granite-Docling` (`258M`) | **`Granite Docling V2 2B`** | IBM's [258M card](https://huggingface.co/ibm-granite/granite-docling-258M) explicitly marks `granite-docling-v2-2b` and `500m` as the supported successors. V2 2B cuts DocLang-converted character error by >5× (`95.8%` vs `76.7%` 1−NED pooled across 10 benchmarks, [V2 2B card](https://huggingface.co/ibm-granite/granite-docling-v2-2b)). |
| `Chandra` (v1) | **`Chandra 2`** (`chandra-ocr-2`) | Released March 2026 (`chandra-ocr` 0.3.0), improves olmOCR-bench from **83.1±0.9** to **85.8±0.8** (#1 open model on olmOCR-bench) and multilingual accuracy from 69.4% to 77.8% ([model card](https://huggingface.co/datalab-to/chandra-ocr-2)). |
| `PP-OCRv5` | **`PP-OCRv6`** (`medium`) | Released June 2026 in `PaddleOCR 3.7.0` and now the default general OCR pipeline; achieves **+4.6% detection** and **+5.1% recognition** over `PP-OCRv5_server` with **5.2×** CPU speedup ([PaddleOCR OCR docs](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/OCR.en.md)). |
| `Docling`, `PaddleOCR-VL`, `Tesseract 5`, `olmOCR 2`, `PP-StructureV3`, `Marker` | **Kept & version-pinned** | Confirmed as current families. `Docling`, `PaddleOCR-VL`, and `Tesseract` are already decided by the user for the First Four. `Marker` is updated to `v2.2.0` (code is now **Apache-2.0**, weights modified OpenRAIL-M with $5M cap). |

### Note on Top Live-Leaderboard Candidates for Optional User Swap
On the live [OmniDocBench `v1.6_full`](https://github.com/opendatalab/OmniDocBench) table, several newer specialized VLMs sit above `95.0`: `Sangfor-OCR` (1.2B, `97.12`, Apache-2.0 — not confirmed on HF), `Youtu-Parsing-Omni` (5B, `97.11`, custom `youtu-parsing` license), `OXR-1.0` (1.3B, `97.03`, OXR Open Source License with $2M cap), `TeleOCR` (1.2B, `96.91`, Apache-2.0), `OvisOCR3` (0.8B, `96.69`, Apache-2.0), `MiniCPM-OCR 1.0` (1.3B, `96.44`, Apache-2.0), `PaddleOCR-VL-1.6` (0.9B, `96.34`, Apache-2.0), and `GLM-OCR` (0.9B, `95.22`, MIT).
- Because `PaddleOCR-VL` is already user-decided for the First Four, it is kept as #2 (`PaddlePaddle/PaddleOCR-VL`), while noting that `PaddleOCR-VL-1.6` (`PaddlePaddle/PaddleOCR-VL-1.6@132c45f52c0a`, Apache-2.0, `96.34` on `v1.6_full`) is a plug-and-play weight upgrade (`--pipeline_version v1.6`).
- If the user wishes to replace a mid-pack specialized VLM (such as `DeepSeek-OCR 2` at `90.25`) with a top-leaderboard model before approving the wave-one list, **`OvisOCR3`** (`ATH-MaaS/OvisOCR3@5b252386ba61`, Apache-2.0, `96.69` on `v1.6_full`, single-pass vLLM) or **`GLM-OCR`** (`zai-org/GLM-OCR@2e85a62840cc`, MIT, `95.22` on `v1.6_full`) are the cleanest candidates.

---

## 3. General-Purpose Model for the First Four & Validation Gate Selection

### Proposal for First Four General-Purpose Model: `Qwen3.5-9B`
- **Why `Qwen3.5-9B` over `Gemma 4 12B`**:
  1. **L4 (24 GB) compatibility**: `Qwen3.5-9B` has 9.65B params (~19.3 GB BF16 weights), which can run on `large` and on `l4` (24 GB) with a bounded `--max-model-len` (e.g. `16384`), whereas `Gemma 4 12B` is 11.96B params (~23.9 GB BF16 weights) and cannot leave KV-cache headroom on a 24 GB L4 in BF16.
  2. **License & gating**: Apache-2.0, ungated (`confirmed at source`).
  3. **Published OmniDocBench overall score**: `Qwen3.5-9B` publishes an explicit OmniDocBench v1.5 Overall score of **87.7** on its [model card](https://huggingface.co/Qwen/Qwen3.5-9B), whereas the Gemma 4 card reports average edit distance (`0.164`) rather than the 3-metric OmniDocBench composite `Overall`.

### Best Two Models for the Validation Gate
Before any benchmark number is published, our OmniDocBench `Overall` score for at least two models must land within **1.5 points** of the score their authors published (or the report explains the gap):

1. **For Step 3 (First Four)**:
   - **`PaddleOCR-VL`** (`94.18` on OmniDocBench `v1.6_full`, `92.86` on `v1.5`) — `confirmed at source` in [`opendatalab/OmniDocBench`](https://github.com/opendatalab/OmniDocBench) (`main` and `v1_5`).
   - **`Qwen3.5-9B`** (`87.7` on OmniDocBench `v1.5`) — `confirmed at source` on [`Qwen/Qwen3.5-9B`](https://huggingface.co/Qwen/Qwen3.5-9B).
   *(Neither `Docling` nor `Tesseract 5` has a published OmniDocBench `v1.5`/`v1.6` composite `Overall` score.)*

2. **Across Wave One (Strongest Harness Calibration Pair)**:
   - **`PaddleOCR-VL`** (`94.18` on `v1.6_full`, `92.86` on `v1.5`) and **`MinerU2.5-Pro`** (`95.75` on `v1.6_full`, [`opendatalab/MinerU2.5-Pro-2605-1.2B`](https://huggingface.co/opendatalab/MinerU2.5-Pro-2605-1.2B)). Both are specialized OCR models whose exact inference recipes (`PaddleOCRVL` / `MinerUClient`) are fixed by their authors and evaluated directly in `opendatalab/OmniDocBench`, minimizing prompt sensitivity during harness validation.

---

## 4. Per-Model Confirmed Specifications

### 1. `docling` — Docling (`pipeline`, First four)
- **Version & weights pin**: `docling==2.155.0` ([release v2.155.0](https://github.com/docling-project/docling/releases/tag/v2.155.0)); default layout model `docling-project/docling-layout-heron` pinned at `8f39ad3c0b4c58e9c2d2c84a38465abf757272d8` ([HF API](https://huggingface.co/docling-project/docling-layout-heron)). (`confirmed at source`)
- **License & commercial use**: Docling code is **MIT** ([LICENSE](https://github.com/docling-project/docling/blob/main/LICENSE)); `docling-layout-heron` is **Apache-2.0** ([HF card](https://huggingface.co/docling-project/docling-layout-heron)). Commercial use: **allowed (`yes`)**. (`confirmed at source`)
- **Size & GPU memory**: `docling-layout-heron` is **42.9M** F32 parameters (~172 MB) ([HF API](https://huggingface.co/docling-project/docling-layout-heron)); combined with TableFormer (`ACCURATE` default) and RapidOCR it runs on CPU (`cpu16`) or GPU (`l4`, `large`). Minimum GPU VRAM not published (`not confirmed`; runs comfortably on CPU and easily fits in 24 GB L4).
- **Documented serving setup**: Python SDK `DocumentConverter()` ([README](https://github.com/docling-project/docling/blob/main/README.md)), default `PdfPipelineOptions` uses `DOCLING_LAYOUT_HERON`, `TableFormerMode.ACCURATE`, and `RapidOcrOptions` ([`pipeline_options.py`](https://github.com/docling-project/docling/blob/main/docling/datamodel/pipeline_options.py)). No prompt; accepts image files directly. Precision: FP32 default. (`confirmed at source`)
- **Output format & boxes**: `result.document.export_to_markdown()`, HTML, lossless JSON (`DoclingDocument`), DocTags/DocLang. **Returns boxes: Yes** (element bounding boxes in `DoclingDocument` JSON/provenance). (`confirmed at source`)
- **Published scores**: Evaluated in [OmniDocBench `v1_0`](https://github.com/opendatalab/OmniDocBench/tree/v1_0) as `Docling-2.14.0` using per-language edit distance (`0.589` EN / `0.909` ZH; no `v1.5`/`v1.6` composite `Overall`). On `olmOCR-bench` (8 splits), Marker's [benchmark table](https://github.com/datalab-to/marker#olmocr-bench) reports `docling (GPU)` at **50.3** overall. (`confirmed at source`)

### 2. `paddleocr-vl` — PaddleOCR-VL (`ocr_vlm`, First four)
- **Version & weights pin**: `PaddlePaddle/PaddleOCR-VL` pinned at `dae2996584399c9fb7eabfeecf8acd2c7cae95b7` with `paddleocr[doc-parser]>=3.4.0` (`--pipeline_version v1`) ([HF card](https://huggingface.co/PaddlePaddle/PaddleOCR-VL)). Note: `PaddleOCR-VL-1.6` (`132c45f52c0a26ed5a6b2f6bd8e3985794cc27dd`) is newer (`confirmed at source`), kept as documented upgrade option.
- **License & commercial use**: **Apache-2.0** ([LICENSE](https://huggingface.co/PaddlePaddle/PaddleOCR-VL/blob/main/LICENSE)). Commercial use: **allowed (`yes`)**. (`confirmed at source`)
- **Size & GPU memory**: **0.96B** BF16 parameters (`958,588,736` safetensors, ~1.9 GB weights) + `PP-DocLayoutV2` layout model ([HF card](https://huggingface.co/PaddlePaddle/PaddleOCR-VL)). Exact minimum VRAM not stated in card (`not confirmed`); ~1.9 GB weights fit easily on `l4` (24 GB).
- **Documented serving setup**: Two-stage pipeline (`PP-DocLayoutV2` + `PaddleOCR-VL-0.9B`), accelerated via `vllm` / `paddleocr genai_server --model_name PaddleOCR-VL-0.9B --backend vllm` and `PaddleOCRVL(pipeline_version="v1", vl_rec_backend="vllm-server")` ([HF card](https://huggingface.co/PaddlePaddle/PaddleOCR-VL), [PaddleOCR-VL docs](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/PaddleOCR-VL.en.md)). Precision: BF16. Element prompts built into pipeline (`"OCR:"`, `"Table Recognition:"`, `"Formula Recognition:"`, `"Chart Recognition:"`). Dynamic NaViT resolution (`max_pixels` configurable). (`confirmed at source`)
- **Output format & boxes**: `res.save_to_markdown()` and `res.save_to_json()`. **Returns boxes: Yes** (`PP-DocLayoutV2` region bounding boxes in JSON output). (`confirmed at source`)
- **Published scores**: OmniDocBench `v1.6_full` Overall **94.18** (TextEdit `0.040`, FormulaCDM `95.91`, TableTEDS `90.65`, ReadOrder `0.135`) and `v1.5` Overall **92.86** ([OmniDocBench](https://github.com/opendatalab/OmniDocBench)); `olmOCR-bench` Overall **80.0±1.0** (author-reported, [olmOCR README](https://github.com/allenai/olmocr/blob/main/README.md)). (`confirmed at source`)

### 3. `tesseract` — Tesseract OCR `5.5.5` (`cpu_classic`, First four)
- **Version & weights pin**: `tesseract` release `5.5.5` ([release 5.5.5](https://github.com/tesseract-ocr/tesseract/releases/tag/5.5.5)) with `tesseract-ocr/tessdata_fast` pinned at `87416418657359cb625c412a48b6e1d6d41c29bd` ([commits](https://github.com/tesseract-ocr/tessdata_fast/commits/main)). (`confirmed at source`)
- **License & commercial use**: **Apache-2.0** ([LICENSE](https://github.com/tesseract-ocr/tesseract/blob/main/LICENSE); Leptonica dependency is BSD 2-clause). Commercial use: **allowed (`yes`)**. (`confirmed at source`)
- **Size & GPU memory**: CPU-only LSTM engine; `tessdata_fast` `eng.traineddata` is a few MB. Supported shape: `cpu16`. (`confirmed at source`)
- **Documented serving setup**: CLI `tesseract <image> <outbase> -l <lang> --oem 1 --psm 3` (LSTM engine, automatic page segmentation; `txt` and `tsv`/`hocr` renderers) ([README](https://github.com/tesseract-ocr/tesseract/blob/main/README.md)). No prompt or GPU precision. (`confirmed at source`)
- **Output format & boxes**: Plain text (`txt`), `hOCR`, `TSV`, `ALTO`, `PAGE`; adapter writes plain text/Markdown. **Returns boxes: Yes** (word/line bounding boxes in `tsv`/`hocr` output). (`confirmed at source`)
- **Published scores**: OmniDocBench `v1_0` Text Recognition (component-level normalized edit distance, lower is better): EN `0.096`, ZH `0.551` ([OmniDocBench v1_0](https://github.com/opendatalab/OmniDocBench/tree/v1_0)); no OmniDocBench End2End or `olmOCR-bench` score published (`confirmed at source`). (Note: Marker's `OmniParseBench` table reports `Tesseract 5` at `5.9`, a different benchmark.)

### 4. `qwen3.5-9b` — Qwen3.5-9B (`general_vlm`, First four)
- **Version & weights pin**: `Qwen/Qwen3.5-9B` pinned at `c202236235762e1c871ad0ccb60c8ee5ba337b9a` ([HF card](https://huggingface.co/Qwen/Qwen3.5-9B)). (`confirmed at source`)
- **License & commercial use**: **Apache-2.0**, ungated ([LICENSE](https://huggingface.co/Qwen/Qwen3.5-9B/blob/main/LICENSE)). Commercial use: **allowed (`yes`)**. (`confirmed at source`)
- **Size & GPU memory**: **9.65B** BF16/F32 parameters (`9,653,104,368` safetensors, ~19.3 GB BF16 weights). Minimum VRAM not stated in card (`not confirmed`); runs cleanly on `large` (40/96 GB) and fits on `l4` (24 GB) when `--max-model-len` is capped (card notes OOM at default 262,144 context can be resolved by reducing `--max-model-len`).
- **Documented serving setup**: `vllm serve Qwen/Qwen3.5-9B --port 8000 --tensor-parallel-size 1 --max-model-len <len>` (with `chat_template_kwargs: {"enable_thinking": false}` for non-thinking direct output; recommended non-thinking sampling `temperature=0.7, top_p=0.8, top_k=20, presence_penalty=1.5` or greedy for deterministic OCR) ([HF card](https://huggingface.co/Qwen/Qwen3.5-9B)). Dynamic resolution (`shortest_edge: 4096, longest_edge: 469762048` overridable). Prompt: standardized OCR-to-Markdown user prompt. (`confirmed at source`)
- **Output format & boxes**: Free-form text/Markdown. **Returns boxes: No** in Markdown mode (supports grounding only if explicitly prompted). (`confirmed at source`)
- **Published scores**: OmniDocBench `1.5` Overall **87.7** ([HF card](https://huggingface.co/Qwen/Qwen3.5-9B)); `olmOCR-bench` score not published (`confirmed at source` absent from official card and olmOCR repo).

### 5. `mineru2.5-pro` — MinerU2.5-Pro (`2605-1.2B`) (`ocr_vlm`, Wave one)
- **Version & weights pin**: `opendatalab/MinerU2.5-Pro-2605-1.2B` pinned at `08aaea840498d49ce16247b6263196cf02814885`, with `mineru-vl-utils[vllm]` ([HF card](https://huggingface.co/opendatalab/MinerU2.5-Pro-2605-1.2B)). (`confirmed at source`)
- **License & commercial use**: **Apache-2.0** ([HF card](https://huggingface.co/opendatalab/MinerU2.5-Pro-2605-1.2B)). Commercial use: **allowed (`yes`)**. (`confirmed at source`)
- **Size & GPU memory**: **1.16B** BF16 parameters (`1,156,026,624` safetensors, ~2.3 GB BF16 weights). Tested by authors on A100 at 2.12 fps (`confirmed at source`); minimum VRAM not stated (`not confirmed`), ~2.3 GB weights fit easily on `l4` (24 GB).
- **Documented serving setup**: `vllm-engine` / `vllm-async-engine` via `MinerUClient(backend="vllm-engine", vllm_llm=llm, image_analysis=False)` with `logits_processors=[MinerULogitsProcessor]` (for `vllm>=0.10.1`) and `client.two_step_extract(image)` -> `json2md(content_list)` ([HF card](https://huggingface.co/opendatalab/MinerU2.5-Pro-2605-1.2B)). Two-step layout + content prompts handled by `mineru-vl-utils`. Precision: BF16 (`auto`). (`confirmed at source`)
- **Output format & boxes**: Structured JSON `content_list` converted to Markdown via `json2md`. **Returns boxes: Yes** (layout step outputs bounding boxes per block). (`confirmed at source`)
- **Published scores**: OmniDocBench `v1.6_full` Overall **95.75** in [`opendatalab/OmniDocBench`](https://github.com/opendatalab/OmniDocBench) (listed in the model-version table as `MinerU2.5-Pro-2605-1.2B`) and **95.72** for `2605` on the [model card](https://huggingface.co/opendatalab/MinerU2.5-Pro-2605-1.2B). No official `olmOCR-bench` score published (`not confirmed`; Marker's README lists `MinerU 2.5-Pro` on OmniParseBench only, while `olmOCR` README lists `MinerU 2.5.4` at `75.2±1.1`).

### 6. `dots.mocr` — dots.mocr (`3B`) (`ocr_vlm`, Wave one)
- **Version & weights pin**: `dots-studio/dots.mocr` (also mirrored at `rednote-hilab/dots.mocr`) pinned at `7c53434cd403d2e7f5f1d745eb2a2467a6473423` ([HF card](https://huggingface.co/dots-studio/dots.mocr), [GitHub](https://github.com/rednote-hilab/dots.mocr)). (`confirmed at source`)
- **License & commercial use**: **MIT** ([GitHub LICENSE](https://github.com/rednote-hilab/dots.mocr/blob/master/LICENSE) and [HF card](https://huggingface.co/dots-studio/dots.mocr)). Commercial use: **allowed (`yes`)**. (`confirmed at source`)
- **Size & GPU memory**: **3.04B** BF16 parameters (`3,039,179,264` safetensors, ~6.1 GB BF16 weights). Minimum VRAM not stated (`not confirmed`); ~6.1 GB weights fit comfortably on `l4` (24 GB).
- **Documented serving setup**: `vllm serve rednote-hilab/dots.mocr --tensor-parallel-size 1 --gpu-memory-utilization 0.9 --chat-template-content-format string --trust-remote-code` (`vllm>=0.11.0`, `vllm/vllm-openai:v0.17.1` documented) with `DotsMOCRParser` / `prompt_layout_all_en` (`max_new_tokens=24000`, BF16) ([GitHub README](https://github.com/rednote-hilab/dots.mocr/blob/master/README.md)). Note: authors document `_nohf.md` variant excluding Page-header/Page-footer for OmniDocBench/olmOCR-bench. (`confirmed at source`)
- **Output format & boxes**: Single JSON array (`bbox`, `category`, `text` with Markdown/LaTeX/HTML tables) converted to `.md`. **Returns boxes: Yes** (`[x1, y1, x2, y2]` per layout element). (`confirmed at source`)
- **Published scores**: `olmOCR-bench` Overall **83.9±0.9** (note: authors delete Page-header and Page-footer cells in markdown, [GitHub README](https://github.com/rednote-hilab/dots.mocr/blob/master/README.md)); OmniDocBench `v1.5` partial metrics `TextEdit` **0.031** and `ReadOrderEdit` **0.029** (Formula/Table omitted by authors on `v1.5`; no `v1.6` Overall score published). (`confirmed at source`)

### 7. `deepseek-ocr-2` — DeepSeek-OCR 2 (`3B`) (`ocr_vlm`, Wave one)
- **Version & weights pin**: `deepseek-ai/DeepSeek-OCR-2` pinned at `aaa02f3811945a91062062994c5c4a3f4c0af2b0` ([HF card](https://huggingface.co/deepseek-ai/DeepSeek-OCR-2)). (`confirmed at source`)
- **License & commercial use**: **Apache-2.0** ([LICENSE.txt](https://huggingface.co/deepseek-ai/DeepSeek-OCR-2/blob/main/LICENSE.txt)). Commercial use: **allowed (`yes`)**. (`confirmed at source`)
- **Size & GPU memory**: **3.39B** BF16 parameters (`3,389,119,360` safetensors, ~6.8 GB BF16 weights). Minimum VRAM not stated (`not confirmed`); ~6.8 GB weights fit comfortably on `l4` (24 GB).
- **Documented serving setup**: `vllm==0.8.5` (`run_dpsk_ocr2_eval_batch.py`) or `transformers==4.46.3` + `flash-attn==2.7.3` (`torch.bfloat16`, `trust_remote_code=True`), prompt `"<image>\n<|grounding|>Convert the document to markdown. "`, dynamic resolution `base_size=1024, image_size=768, crop_mode=True` ([HF card](https://huggingface.co/deepseek-ai/DeepSeek-OCR-2), [GitHub README](https://github.com/deepseek-ai/DeepSeek-OCR-2/blob/main/README.md)). (`confirmed at source`)
- **Output format & boxes**: Grounded Markdown with layout tags. **Returns boxes: Yes** (via `<|grounding|>` detection coordinates in raw output). (`confirmed at source`)
- **Published scores**: OmniDocBench `v1.6_full` Overall **90.25** (TextEdit `0.050`, FormulaCDM `91.84`, TableTEDS `83.89`) and `v1.5` Overall **89.17** ([OmniDocBench](https://github.com/opendatalab/OmniDocBench), [`v1_5`](https://github.com/opendatalab/OmniDocBench/tree/v1_5)). No `olmOCR-bench` score published (`confirmed at source` absent from olmOCR repo; Marker's OmniParseBench table lists `75.2`).

### 8. `olmocr-2` — olmOCR 2 (`7B-1025-FP8`) (`ocr_vlm`, Wave one)
- **Version & weights pin**: `allenai/olmOCR-2-7B-1025-FP8` pinned at `40bd7202494b8264ee17ada08b401b5aab7a9ce1` with `olmocr>=0.4.0` ([HF card](https://huggingface.co/allenai/olmOCR-2-7B-1025-FP8)). (`confirmed at source`)
- **License & commercial use**: **Apache-2.0** ([HF card](https://huggingface.co/allenai/olmOCR-2-7B-1025-FP8), [GitHub LICENSE](https://github.com/allenai/olmocr/blob/main/LICENSE)). Commercial use: **allowed (`yes`)**. (`confirmed at source`)
- **Size & GPU memory**: **8.29B** parameters (`6.53B` `F8_E4M3` + `1.77B` `BF16`, ~10.0 GB weights). Authors document **at least 12 GB GPU RAM** (`confirmed at source` in [olmOCR README](https://github.com/allenai/olmocr/blob/main/README.md)); fits on `l4` (24 GB, native FP8 on Ada Lovelace) and `large`.
- **Documented serving setup**: `vllm` inference pipeline via `olmocr[gpu]` (`pip install olmocr[gpu]`), page image rendered with `target_longest_image_dim=1288`, prompt `build_no_anchoring_v4_yaml_prompt()`, temperature scaling (`0.1` initial) and blank/rotation retries ([HF card](https://huggingface.co/allenai/olmOCR-2-7B-1025-FP8), [GitHub README](https://github.com/allenai/olmocr/blob/main/README.md)). (`confirmed at source`)
- **Output format & boxes**: YAML metadata header + Markdown text (`olmOCR` strips YAML to Markdown). **Returns boxes: No** (`confirmed at source`).
- **Published scores**: `olmOCR-bench` (`v0.4.0`) Overall **82.4±1.1** (`confirmed at source` on [HF card](https://huggingface.co/allenai/olmOCR-2-7B-1025-FP8) and [olmOCR README](https://github.com/allenai/olmocr/blob/main/README.md)). No `OmniDocBench` score published for `olmOCR-2` (`v1` scored `85.74` on `v1.6_full` and `81.79` on `v1.5`).

### 9. `granite-docling-v2-2b` — Granite Docling V2 2B (`ocr_vlm`, Wave one)
- **Version & weights pin**: `ibm-granite/granite-docling-v2-2b` pinned at `1a542535d21bf6cc423f9b0fa96e94641b65217a` ([HF card](https://huggingface.co/ibm-granite/granite-docling-v2-2b)). (`confirmed at source`)
- **License & commercial use**: **Apache-2.0** ([HF card](https://huggingface.co/ibm-granite/granite-docling-v2-2b)). Commercial use: **allowed (`yes`)**. (`confirmed at source`)
- **Size & GPU memory**: **2.68B** stored BF16 parameters (`2.2B` active model + output head + 208M MTP heads); card explicitly states **~6 GB in bfloat16** (`confirmed at source` on [HF card](https://huggingface.co/ibm-granite/granite-docling-v2-2b)), fitting easily on `l4` (24 GB).
- **Documented serving setup**: `vllm serve ibm-granite/granite-docling-v2-2b --model-impl transformers --max-model-len 32768 --max-num-batched-tokens 16384 --limit-mm-per-prompt '{"image": 1}' --speculative-config '{"method": "mtp", "num_speculative_tokens": 3}'` with `temperature=0.0`, `max_tokens=16384`, `skip_special_tokens=False`, prompt `"<doclang>"`, and 144 DPI image input ([HF card](https://huggingface.co/ibm-granite/granite-docling-v2-2b)). (`confirmed at source`)
- **Output format & boxes**: DocLang XML converted to Markdown/HTML/JSON via `DocLangDocDeserializer().deserialize_str(doclang).export_to_markdown()`. **Returns boxes: Yes** (512×512 grid location tokens on every element). (`confirmed at source`)
- **Published scores**: No official `opendatalab/OmniDocBench` or `allenai/olmOCR-bench` score published; IBM's card reports **95.6** on DocLang-converted OmniDocBench 1.6 and **98.2** on DocLang-converted olmOCR-Bench, explicitly warning those numbers are **not comparable** to original leaderboards (`confirmed at source` on [HF card](https://huggingface.co/ibm-granite/granite-docling-v2-2b)).

### 10. `chandra-2` — Chandra 2 (`ocr_vlm`, Wave one)
- **Version & weights pin**: `datalab-to/chandra-ocr-2` pinned at `af93b47dba1b47b6640c86ccf487ed2260ab9a09` with `chandra-ocr==0.3.0` ([HF card](https://huggingface.co/datalab-to/chandra-ocr-2), [release v0.3.0](https://github.com/datalab-to/chandra/releases/tag/v0.3.0)). (`confirmed at source`)
- **License & commercial use**: Code is **Apache-2.0**; weights are **Modified AI Pubs Open RAIL-M** ([HF LICENSE](https://huggingface.co/datalab-to/chandra-ocr-2/blob/main/LICENSE), [GitHub README](https://github.com/datalab-to/chandra/blob/master/README.md)). Commercial use: **`restricted`** (free for personal, research, and entities <=$2M annual revenue and <=$2M total funding, and cannot compete with Datalab API). (`confirmed at source`)
- **Size & GPU memory**: **5.30B** BF16 parameters (`5,295,564,288` safetensors, ~10.6 GB BF16 weights). Minimum VRAM not stated (`not confirmed`); ~10.6 GB weights fit on `l4` (24 GB).
- **Documented serving setup**: `chandra_vllm` / `vllm serve datalab-to/chandra-ocr-2` + `InferenceManager(method="vllm")` with `prompt_type="ocr_layout"`, `MAX_OUTPUT_TOKENS=12384`, `IMAGE_DPI=192`, `MIN_IMAGE_DIM=1536`, BF16 ([HF card](https://huggingface.co/datalab-to/chandra-ocr-2), [`settings.py`](https://github.com/datalab-to/chandra/blob/master/chandra/settings.py)). (`confirmed at source`)
- **Output format & boxes**: Markdown, HTML, and `<filename>_chunks.json`. **Returns boxes: Yes** (layout block chunks with bounding boxes on a 0–1000 scale). (`confirmed at source`)
- **Published scores**: `olmOCR-bench` Overall **85.8±0.8** (`confirmed at source` on [HF card](https://huggingface.co/datalab-to/chandra-ocr-2)). No `opendatalab/OmniDocBench` score published (`confirmed at source` absent from OmniDocBench README).

### 11. `pp-structurev3` — PP-StructureV3 (`pipeline`, Wave one)
- **Version & weights pin**: `paddleocr==3.7.0` (`PPStructureV3()`, pinned sub-models `PP-DocLayout_plus-L` + `PP-OCRv5`/`v6` + `PP-FormulaNet` + `SLANeXt`) ([PP-StructureV3 docs](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/PP-StructureV3.en.md)). (`confirmed at source`)
- **License & commercial use**: **Apache-2.0** ([PaddleOCR LICENSE](https://github.com/PaddlePaddle/PaddleOCR/blob/main/LICENSE)). Commercial use: **allowed (`yes`)**. (`confirmed at source`)
- **Size & GPU memory**: Multi-module pipeline (`PP-DocLayout_plus-L` 126 MB + detection/recognition/table/formula modules); supports CPU (`cpu16`) and GPU (`l4`, `large`). Minimum GPU VRAM not stated (`not confirmed`).
- **Documented serving setup**: Python API `PPStructureV3()` / CLI `paddleocr pp_structurev3`, FP32/FP16 Paddle Inference or ONNX Runtime / OpenVINO ([PP-StructureV3 docs](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/PP-StructureV3.en.md)). No prompt. (`confirmed at source`)
- **Output format & boxes**: `res.save_to_markdown()` and `res.save_to_json()`. **Returns boxes: Yes** (text, layout, and table cell coordinates). (`confirmed at source`)
- **Published scores**: OmniDocBench `v1.5` Overall **86.73** (TextEdit `0.073`, FormulaCDM `85.79`, TableTEDS `81.68`, ReadOrder `0.073`, [`OmniDocBench v1_5`](https://github.com/opendatalab/OmniDocBench/tree/v1_5)). No `olmOCR-bench` score published (`confirmed at source` absent from olmOCR repo).

### 12. `marker` — Marker `2.2.0` (`pipeline`, Wave one)
- **Version & weights pin**: `marker-pdf==2.2.0` ([release v2.2.0](https://github.com/datalab-to/marker/releases/tag/v2.2.0)), using `datalab-to/surya-ocr-2.5` (`00c843e9cae45611dca0a6dc2c9bbbf2dadaaed3`) and `datalab-to/indra-ocr` (`a04fa100e778192aa54d040a983983c6d3ee4ce5`). (`confirmed at source`)
- **License & commercial use**: Code is **Apache-2.0** ([GitHub LICENSE](https://github.com/datalab-to/marker/blob/master/LICENSE)); model weights use **Modified AI Pubs Open RAIL-M** ([README](https://github.com/datalab-to/marker/blob/master/README.md)). Commercial use: **`restricted`** (free for research, personal use, and startups <=$5M funding/revenue). (`confirmed at source`)
- **Size & GPU memory**: `surya-ocr-2.5` is **0.69B** BF16 params (`689,356,864` safetensors, ~1.4 GB); `indra-ocr` ONNX is **~29 MB** (`1.25M` params reported in safetensors). Runs on `cpu16` (`--mode fast`) and `l4` (`--mode balanced` / `--mode vllm`). Minimum VRAM not stated (`not confirmed`; ~1.4 GB VLM fits easily on `l4`).
- **Documented serving setup**: CLI `marker_single <file> --mode <fast|balanced|vllm> --output_format markdown` (auto-spawns vLLM for Surya 2.5 in `balanced`/`vllm` on GPU, or runs in-process Indra ONNX on CPU in `fast`) ([README](https://github.com/datalab-to/marker/blob/master/README.md)). (`confirmed at source`)
- **Output format & boxes**: Markdown, JSON, HTML, chunks. **Returns boxes: Yes** (JSON / chunks include bounding boxes and layout labels). (`confirmed at source`)
- **Published scores**: `olmOCR-bench` (Marker `v2.2.0`): **83.7** (`--mode vllm`), **76.0** (`--mode balanced`), **66.6** (`--mode fast`) ([README](https://github.com/datalab-to/marker/blob/master/README.md)); OmniDocBench `v1.6_full` Overall **78.44** and `v1.5` **71.30** measured on older `Marker 1.8.2` ([OmniDocBench](https://github.com/opendatalab/OmniDocBench)). (`confirmed at source`)

### 13. `pp-ocrv6` — PP-OCRv6 (`medium`, `cpu_classic`, Wave one)
- **Version & weights pin**: `paddleocr==3.7.0` ([release v3.7.0](https://github.com/PaddlePaddle/PaddleOCR/releases/tag/v3.7.0)), models `PP-OCRv6_medium_det` + `PP-OCRv6_medium_rec` ([OCR docs](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/OCR.en.md)). (`confirmed at source`)
- **License & commercial use**: **Apache-2.0** ([PaddleOCR LICENSE](https://github.com/PaddlePaddle/PaddleOCR/blob/main/LICENSE)). Commercial use: **allowed (`yes`)**. (`confirmed at source`)
- **Size & GPU memory**: **34.5M** parameters (`59.4 MB` det + `73.3 MB` rec = `132.7 MB` on disk). Runs CPU-only on `cpu16` (OpenVINO / ONNX Runtime / Paddle CPU). (`confirmed at source`)
- **Documented serving setup**: `PaddleOCR()` (defaults to `PP-OCRv6_medium` in `3.7.0`) or `paddleocr ocr -i <img_path>` with CPU inference backend (`paddle_static` / `onnxruntime` / `openvino`) ([OCR docs](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/OCR.en.md)). No prompt. (`confirmed at source`)
- **Output format & boxes**: JSON/text lines with `rec_texts` and `dt_polys` / `rec_boxes` (adapter writes reading-order Markdown). **Returns boxes: Yes** (text line polygons/boxes). (`confirmed at source`)
- **Published scores**: No OmniDocBench or `olmOCR-bench` score published (`confirmed at source` absent from both repos).

### 14. `gemma-4-12b` — Gemma 4 12B Unified (`general_vlm`, Wave one)
- **Version & weights pin**: `google/gemma-4-12B-it` pinned at `43c9d014b231474fa7212dbb48a762566c2b255d` ([HF card](https://huggingface.co/google/gemma-4-12B-it)). (`confirmed at source`)
- **License & commercial use**: **Apache-2.0**, ungated ([Gemma 4 license](https://ai.google.dev/gemma/docs/gemma_4_license), [HF card](https://huggingface.co/google/gemma-4-12B-it)). Commercial use: **allowed (`yes`)**. (`confirmed at source`)
- **Size & GPU memory**: **11.96B** BF16 parameters (`11,959,730,224` safetensors, ~23.9 GB BF16 weights). Minimum VRAM not stated (`not confirmed`); ~23.9 GB BF16 weights require `large` (40 GB A100 or 96 GB RTX PRO 6000) in unquantized BF16.
- **Documented serving setup**: `transformers` (`AutoModelForMultimodalLM`, `dtype="auto"` / BF16) or `vllm` OpenAI-compatible serving; `enable_thinking=False`; image placed **before** text in user content; visual token budget **`1120`** recommended for OCR/document parsing; sampling `temperature=1.0, top_p=0.95, top_k=64` (or greedy `do_sample=False` for deterministic benchmark runs) ([HF card](https://huggingface.co/google/gemma-4-12B-it)). (`confirmed at source`)
- **Output format & boxes**: Free-form text/Markdown. **Returns boxes: No** in Markdown mode (pointing/detection only if explicitly prompted). (`confirmed at source`)
- **Published scores**: OmniDocBench `1.5` average edit distance **0.164** (lower is better; `confirmed at source` on [HF card](https://huggingface.co/google/gemma-4-12B-it); 3-metric composite `Overall` not published). No `olmOCR-bench` score published (`confirmed at source` absent from olmOCR repo).
