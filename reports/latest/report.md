# OCR Benchmark Report

## 1. Headline Table

> **Partial Coverage Notice:** 13 of 16 configured models have complete wave 1 results.

**Results date:** `2026-12-08` | **Price date:** `2026-12-02` (`us-central1`) | **Validation gate:** NOT PASSED (>= 2 models within 1.5 pts)

| Model | Kind | License | Commercial Use | Headline Accuracy | Cheapest Shape | Pages/s | Cost / 1k Pages (On-Demand) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Chandra 2 (chandra-ocr-2) | ocr_vlm | Apache-2.0 | restricted | 91.85 (sample) | rtxpro6000 | 0.07 | $17.7734 |
| DeepSeek-OCR 2 (3B) | ocr_vlm | Apache-2.0 | yes | 90.96 (sample) | — | — | — |
| Docling 2.155.0 | pipeline | MIT | yes | 55.00 (olmocr_bench) | cpu16 | 0.26 | $0.8425 |
| dots.mocr (3B) | ocr_vlm | MIT | yes | 42.27 (omnidocbench) | rtxpro6000 | 0.42 | $3.0005 |
| Gemma 4 12B Unified (it) | general_vlm | Apache-2.0 | yes | 96.64 (sample) | — | — | — |
| GLM-OCR (0.9B) | ocr_vlm | MIT | yes | 89.00 (sample) | — | — | — |
| Granite Docling V2 2B | ocr_vlm | Apache-2.0 | yes | 96.87 (sample) | — | — | — |
| Marker 2.2.0 (Surya 2.5 + Indra) | pipeline | Apache-2.0 | restricted | 82.39 (sample) | — | — | — |
| MinerU2.5-Pro (2605-1.2B) | ocr_vlm | Apache-2.0 | yes | 88.05 (sample) | — | — | — |
| olmOCR 2 (7B-1025-FP8) | ocr_vlm | Apache-2.0 | yes | — | rtxpro6000 | 0.36 | $3.4433 |
| OvisOCR3 (0.8B) | ocr_vlm | Apache-2.0 | yes | 95.82 (omnidocbench) | l4 | 0.26 | $0.9133 |
| PaddleOCR-VL-1.6 (0.9B) | ocr_vlm | Apache-2.0 | yes | 96.15 (omnidocbench) | l4 | 0.18 | $1.3467 |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | cpu_classic | Apache-2.0 | yes | 85.14 (sample) | — | — | — |
| PP-StructureV3 (PaddleOCR 3.7.0) | pipeline | Apache-2.0 | yes | 89.96 (sample) | — | — | — |
| Qwen3.5-9B | general_vlm | Apache-2.0 | yes | 86.71 (omnidocbench) | rtxpro6000 | 0.25 | $5.0957 |
| Tesseract OCR 5.5.5 | cpu_classic | Apache-2.0 | yes | 21.35 (omnidocbench) | cpu16 | 1.76 | $0.1264 |

## 2. Main Cost-vs-Accuracy Chart

![Cost vs. Accuracy](charts/cost_vs_accuracy.svg)

## 3. Speed and Cost by Machine Shape

![Throughput by Machine Shape](charts/speed_by_shape.svg)

| Model | Shape | Status | Best PIF | Pages/s (Median / Range) | Latency p1 (Med / p95) | Startup | CPU-Bound | On-Demand / 1k | Flex-Start / 1k | Spot / 1k | 1y CUD / 1k | 3y CUD / 1k |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Chandra 2 (chandra-ocr-2) | l4 (g2-standard-8) | failed_permanent | 1 | 0.00 (0.00-0.00) | 0.000s / 0.000s | 473.0s | no | — | — | — | — | — |
| Chandra 2 (chandra-ocr-2) | rtxpro6000 (g4-standard-48) | finished | 1 | 0.07 (0.07-0.07) | 11.274s / 31.071s | 592.4s | no | $17.7734 | $8.9084 | $6.8906 | $12.2772 | $7.8424 |
| DeepSeek-OCR 2 (3B) | l4 (g2-standard-8) | failed_permanent | 1 | 0.00 (0.00-0.00) | 0.000s / 0.000s | 245.0s | no | — | — | — | — | — |
| DeepSeek-OCR 2 (3B) | rtxpro6000 (g4-standard-48) | failed_permanent | 1 | 0.00 (0.00-0.00) | 0.000s / 0.000s | 234.0s | no | — | — | — | — | — |
| Docling 2.155.0 | cpu16 (c4-standard-16) | finished | 8 | 0.26 (0.25-0.27) | 5.854s / 14.742s | 104.7s | no | $0.8425 | — | $0.5089 | $0.5351 | $0.3855 |
| Docling 2.155.0 | l4 (g2-standard-8) | finished | 8 | 0.15 (0.14-0.15) | 8.038s / 21.749s | 178.0s | YES | $1.6592 | $1.6592 | $1.0035 | $1.0550 | $0.7611 |
| Docling 2.155.0 | rtxpro6000 (g4-standard-48) | finished | 8 | 0.61 (0.60-0.61) | 2.237s / 5.286s | 118.0s | no | $2.0528 | $1.0289 | $0.7959 | $1.4180 | $0.9058 |
| dots.mocr (3B) | l4 (g2-standard-8) | finished (invalid: >1% failed) | 32 | 0.13 (0.13-0.14) | 22.796s / 61.285s | 1223.1s | no | — | — | — | — | — |
| dots.mocr (3B) | rtxpro6000 (g4-standard-48) | finished | 32 | 0.42 (0.41-0.45) | 5.774s / 12.278s | 477.0s | no | $3.0005 | $1.5039 | $1.1633 | $2.0727 | $1.3240 |
| Gemma 4 12B Unified (it) | rtxpro6000 (g4-standard-48) | failed_permanent | 1 | 0.00 (0.00-0.00) | 0.000s / 0.000s | 565.0s | no | — | — | — | — | — |
| GLM-OCR (0.9B) | l4 (g2-standard-8) | failed_permanent | 1 | 0.00 (0.00-0.00) | 0.000s / 0.000s | 491.0s | no | — | — | — | — | — |
| GLM-OCR (0.9B) | rtxpro6000 (g4-standard-48) | failed_permanent | 1 | 0.00 (0.00-0.00) | 0.000s / 0.000s | 52.0s | no | — | — | — | — | — |
| Granite Docling V2 2B | l4 (g2-standard-8) | failed_permanent | 1 | 0.00 (0.00-0.00) | 0.000s / 0.000s | 436.0s | no | — | — | — | — | — |
| Granite Docling V2 2B | rtxpro6000 (g4-standard-48) | failed_permanent | 1 | 0.00 (0.00-0.00) | 0.000s / 0.000s | 641.0s | no | — | — | — | — | — |
| Marker 2.2.0 (Surya 2.5 + Indra) | cpu16 (c4-standard-16) | failed_permanent | 1 | 0.00 (0.00-0.00) | 0.000s / 0.000s | 167.0s | no | — | — | — | — | — |
| Marker 2.2.0 (Surya 2.5 + Indra) | l4 (g2-standard-8) | failed_permanent | 1 | 0.00 (0.00-0.00) | 0.000s / 0.000s | 194.0s | no | — | — | — | — | — |
| Marker 2.2.0 (Surya 2.5 + Indra) | rtxpro6000 (g4-standard-48) | failed_permanent | 1 | 0.00 (0.00-0.00) | 0.000s / 0.000s | 410.0s | no | — | — | — | — | — |
| MinerU2.5-Pro (2605-1.2B) | l4 (g2-standard-8) | failed_permanent | 1 | 0.00 (0.00-0.00) | 0.000s / 0.000s | 331.0s | no | — | — | — | — | — |
| MinerU2.5-Pro (2605-1.2B) | rtxpro6000 (g4-standard-48) | failed_permanent | 1 | 0.00 (0.00-0.00) | 0.000s / 0.000s | 230.0s | no | — | — | — | — | — |
| olmOCR 2 (7B-1025-FP8) | l4 (g2-standard-8) | finished (invalid: >1% failed) | 16 | 0.11 (0.09-0.12) | 42.692s / 143.881s | 699.1s | no | — | — | — | — | — |
| olmOCR 2 (7B-1025-FP8) | rtxpro6000 (g4-standard-48) | finished | 16 | 0.36 (0.36-0.37) | 4.366s / 17.205s | 640.0s | no | $3.4433 | $1.7259 | $1.3350 | $2.3785 | $1.5193 |
| OvisOCR3 (0.8B) | l4 (g2-standard-8) | finished | 32 | 0.26 (0.26-0.26) | 14.996s / 32.827s | 526.7s | no | $0.9133 | $0.9133 | $0.5523 | $0.5807 | $0.4189 |
| OvisOCR3 (0.8B) | rtxpro6000 (g4-standard-48) | finished | 32 | 1.01 (1.01-1.02) | 3.127s / 7.711s | 387.0s | no | $1.2356 | $0.6193 | $0.4790 | $0.8535 | $0.5452 |
| PaddleOCR-VL-1.6 (0.9B) | l4 (g2-standard-8) | finished | 32 | 0.18 (0.18-0.18) | 6.806s / 12.916s | 522.3s | no | $1.3467 | $1.3467 | $0.8144 | $0.8563 | $0.6177 |
| PaddleOCR-VL-1.6 (0.9B) | rtxpro6000 (g4-standard-48) | finished | 16 | 0.45 (0.45-0.46) | 2.765s / 3.531s | 288.3s | no | $2.7759 | $1.3913 | $1.0762 | $1.9175 | $1.2248 |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | cpu16 (c4-standard-16) | finished (invalid: >1% failed) | 2 | 0.03 (0.03-0.04) | 31.288s / 47.930s | 21.0s | no | — | — | — | — | — |
| PP-StructureV3 (PaddleOCR 3.7.0) | cpu16 (c4-standard-16) | failed_permanent | 1 | 0.00 (0.00-0.00) | 0.000s / 0.000s | 60.0s | no | — | — | — | — | — |
| Qwen3.5-9B | l4 (g2-standard-8) | failed_permanent | 1 | 0.00 (0.00-0.00) | 0.000s / 0.000s | 798.0s | no | — | — | — | — | — |
| Qwen3.5-9B | rtxpro6000 (g4-standard-48) | finished | 16 | 0.25 (0.23-0.25) | 7.603s / 29.379s | 943.0s | no | $5.0957 | $2.5541 | $1.9756 | $3.5199 | $2.2484 |
| Tesseract OCR 5.5.5 | cpu16 (c4-standard-16) | finished | 16 | 1.76 (1.54-1.85) | 0.854s / 3.274s | 7.0s | no | $0.1264 | — | $0.0763 | $0.0803 | $0.0578 |

### Regional Cost Comparison

| Model | Shape | Region | Available | On-Demand / 1k | Flex / 1k | Spot / 1k |
| --- | --- | --- | --- | --- | --- | --- |
| Chandra 2 (chandra-ocr-2) | l4 | southamerica-east1 | no | — | — | — |
| Chandra 2 (chandra-ocr-2) | rtxpro6000 | southamerica-east1 | yes | $25.4196 | $8.9338 | $13.6998 |
| DeepSeek-OCR 2 (3B) | l4 | southamerica-east1 | no | — | — | — |
| DeepSeek-OCR 2 (3B) | rtxpro6000 | southamerica-east1 | yes | — | — | — |
| Docling 2.155.0 | cpu16 | southamerica-east1 | yes | $1.3378 | — | $0.4988 |
| Docling 2.155.0 | l4 | southamerica-east1 | no | — | — | — |
| Docling 2.155.0 | rtxpro6000 | southamerica-east1 | yes | $2.9359 | $1.0318 | $1.5823 |
| dots.mocr (3B) | l4 | southamerica-east1 | no | — | — | — |
| dots.mocr (3B) | rtxpro6000 | southamerica-east1 | yes | $4.2914 | $1.5082 | $2.3128 |
| Gemma 4 12B Unified (it) | rtxpro6000 | southamerica-east1 | yes | — | — | — |
| GLM-OCR (0.9B) | l4 | southamerica-east1 | no | — | — | — |
| GLM-OCR (0.9B) | rtxpro6000 | southamerica-east1 | yes | — | — | — |
| Granite Docling V2 2B | l4 | southamerica-east1 | no | — | — | — |
| Granite Docling V2 2B | rtxpro6000 | southamerica-east1 | yes | — | — | — |
| Marker 2.2.0 (Surya 2.5 + Indra) | cpu16 | southamerica-east1 | yes | — | — | — |
| Marker 2.2.0 (Surya 2.5 + Indra) | l4 | southamerica-east1 | no | — | — | — |
| Marker 2.2.0 (Surya 2.5 + Indra) | rtxpro6000 | southamerica-east1 | yes | — | — | — |
| MinerU2.5-Pro (2605-1.2B) | l4 | southamerica-east1 | no | — | — | — |
| MinerU2.5-Pro (2605-1.2B) | rtxpro6000 | southamerica-east1 | yes | — | — | — |
| olmOCR 2 (7B-1025-FP8) | l4 | southamerica-east1 | no | — | — | — |
| olmOCR 2 (7B-1025-FP8) | rtxpro6000 | southamerica-east1 | yes | $4.9247 | $1.7308 | $2.6541 |
| OvisOCR3 (0.8B) | l4 | southamerica-east1 | no | — | — | — |
| OvisOCR3 (0.8B) | rtxpro6000 | southamerica-east1 | yes | $1.7672 | $0.6211 | $0.9524 |
| PaddleOCR-VL-1.6 (0.9B) | l4 | southamerica-east1 | no | — | — | — |
| PaddleOCR-VL-1.6 (0.9B) | rtxpro6000 | southamerica-east1 | yes | $3.9701 | $1.3953 | $2.1397 |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | cpu16 | southamerica-east1 | yes | — | — | — |
| PP-StructureV3 (PaddleOCR 3.7.0) | cpu16 | southamerica-east1 | yes | — | — | — |
| Qwen3.5-9B | l4 | southamerica-east1 | no | — | — | — |
| Qwen3.5-9B | rtxpro6000 | southamerica-east1 | yes | $7.2879 | $2.5613 | $3.9278 |
| Tesseract OCR 5.5.5 | cpu16 | southamerica-east1 | yes | $0.2007 | — | $0.0748 |

## 4. Accuracy by Dataset

### olmOCR-bench (`olmocr_bench` v2025.02)

Headline metric: `overall` (higher is better)

Output attribution: **olmOCR-bench** — License: `ODC-BY-1.0 (Open Data Commons Attribution License v1.0 (database); underlying PDFs retain original rights)` | License URL: `https://huggingface.co/datasets/allenai/olmOCR-bench` | Source: `https://huggingface.co/datasets/allenai/olmOCR-bench`

| Model | Status | Overall | Metrics | Pages (OK/Total) |
| --- | --- | --- | --- | --- |
| PaddleOCR-VL-1.6 (0.9B) | finished | 79.60 | by_test_type={'absent': {'pass_rate': 95.9, 'tests': 823}, 'baseline': {'pass_rate': 98.3, 'tests': 1403}, 'math': {'pass_rate': 84.7, 'tests': 3385}, 'order': {'pass_rate': 71.9, 'tests': 1061}, 'present': {'pass_rate': 63.9, 'tests': 721}, 'table': {'pass_rate': 80.5, 'tests': 1020}}, ci95_half_width=1.00, overall_pass_rate=79.60 | 1403/1403 |
| OvisOCR3 (0.8B) | finished | 72.60 | by_test_type={'absent': {'pass_rate': 23.0, 'tests': 823}, 'baseline': {'pass_rate': 99.6, 'tests': 1403}, 'math': {'pass_rate': 88.5, 'tests': 3385}, 'order': {'pass_rate': 77.0, 'tests': 1061}, 'present': {'pass_rate': 62.1, 'tests': 721}, 'table': {'pass_rate': 87.9, 'tests': 1020}}, ci95_half_width=1.00, overall_pass_rate=72.60 | 1403/1403 |
| Qwen3.5-9B | finished | 71.90 | by_test_type={'absent': {'pass_rate': 48.6, 'tests': 823}, 'baseline': {'pass_rate': 98.2, 'tests': 1403}, 'math': {'pass_rate': 85.3, 'tests': 3385}, 'order': {'pass_rate': 69.4, 'tests': 1061}, 'present': {'pass_rate': 52.3, 'tests': 721}, 'table': {'pass_rate': 82.8, 'tests': 1020}}, ci95_half_width=1.00, overall_pass_rate=71.90 | 1391/1403 |
| Docling 2.155.0 | finished | 55.00 | by_test_type={'absent': {'pass_rate': 91.5, 'tests': 823}, 'baseline': {'pass_rate': 95.9, 'tests': 1403}, 'math': {'pass_rate': 0.0, 'tests': 3385}, 'order': {'pass_rate': 62.9, 'tests': 1061}, 'present': {'pass_rate': 58.0, 'tests': 721}, 'table': {'pass_rate': 69.7, 'tests': 1020}}, ci95_half_width=0.80, overall_pass_rate=55.00 | 1400/1403 |
| Tesseract OCR 5.5.5 | finished | 34.20 | by_test_type={'absent': {'pass_rate': 41.7, 'tests': 823}, 'baseline': {'pass_rate': 99.1, 'tests': 1403}, 'math': {'pass_rate': 0.0, 'tests': 3385}, 'order': {'pass_rate': 46.2, 'tests': 1061}, 'present': {'pass_rate': 42.7, 'tests': 721}, 'table': {'pass_rate': 0.3, 'tests': 1020}}, ci95_half_width=0.90, overall_pass_rate=34.20 | 1403/1403 |
| dots.mocr (3B) | finished | 30.90 | by_test_type={'absent': {'pass_rate': 91.9, 'tests': 823}, 'baseline': {'pass_rate': 56.0, 'tests': 1403}, 'math': {'pass_rate': 75.2, 'tests': 3385}, 'order': {'pass_rate': 0.0, 'tests': 1061}, 'present': {'pass_rate': 0.0, 'tests': 721}, 'table': {'pass_rate': 0.0, 'tests': 1020}}, ci95_half_width=0.60, overall_pass_rate=30.90 | 788/1403 |
| Chandra 2 (chandra-ocr-2) | failed_permanent | — | — | 0/0 |
| DeepSeek-OCR 2 (3B) | failed_permanent | — | — | 0/0 |
| Gemma 4 12B Unified (it) | failed_permanent | — | — | 0/0 |
| GLM-OCR (0.9B) | failed_permanent | — | — | 0/0 |
| Granite Docling V2 2B | failed_permanent | — | — | 0/0 |
| Marker 2.2.0 (Surya 2.5 + Indra) | failed_permanent | — | — | 0/0 |
| MinerU2.5-Pro (2605-1.2B) | failed_permanent | — | — | 0/0 |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | failed_permanent | — | — | 0/0 |
| PP-StructureV3 (PaddleOCR 3.7.0) | failed_permanent | — | — | 0/0 |

#### Breakdown by Document Type

| Model | Doc Type | Metrics |
| --- | --- | --- |
| PaddleOCR-VL-1.6 (0.9B) | arxiv_math | overall=86.7, passed=2539, total=2927 |
| PaddleOCR-VL-1.6 (0.9B) | baseline | overall=98.3, passed=1370, total=1394 |
| PaddleOCR-VL-1.6 (0.9B) | headers_footers | overall=95.9, passed=729, total=760 |
| PaddleOCR-VL-1.6 (0.9B) | long_tiny_text | overall=84.8, passed=375, total=442 |
| PaddleOCR-VL-1.6 (0.9B) | multi_column | overall=80.9, passed=715, total=884 |
| PaddleOCR-VL-1.6 (0.9B) | old_scans | overall=38.2, passed=201, total=526 |
| PaddleOCR-VL-1.6 (0.9B) | old_scans_math | overall=71.4, passed=327, total=458 |
| PaddleOCR-VL-1.6 (0.9B) | table_tests | overall=80.5, passed=823, total=1022 |
| OvisOCR3 (0.8B) | arxiv_math | overall=89.7, passed=2626, total=2927 |
| OvisOCR3 (0.8B) | baseline | overall=99.6, passed=1389, total=1394 |
| OvisOCR3 (0.8B) | headers_footers | overall=20.9, passed=159, total=760 |
| OvisOCR3 (0.8B) | long_tiny_text | overall=80.5, passed=356, total=442 |
| OvisOCR3 (0.8B) | multi_column | overall=86.4, passed=764, total=884 |
| OvisOCR3 (0.8B) | old_scans | overall=34.6, passed=182, total=526 |
| OvisOCR3 (0.8B) | old_scans_math | overall=81.0, passed=371, total=458 |
| OvisOCR3 (0.8B) | table_tests | overall=88.0, passed=899, total=1022 |
| Qwen3.5-9B | arxiv_math | overall=85.5, passed=2503, total=2927 |
| Qwen3.5-9B | baseline | overall=98.2, passed=1369, total=1394 |
| Qwen3.5-9B | headers_footers | overall=45.8, passed=348, total=760 |
| Qwen3.5-9B | long_tiny_text | overall=74.2, passed=328, total=442 |
| Qwen3.5-9B | multi_column | overall=82.4, passed=728, total=884 |
| Qwen3.5-9B | old_scans | overall=22.1, passed=116, total=526 |
| Qwen3.5-9B | old_scans_math | overall=84.3, passed=386, total=458 |
| Qwen3.5-9B | table_tests | overall=82.9, passed=847, total=1022 |
| Docling 2.155.0 | arxiv_math | overall=0.0, passed=0, total=2927 |
| Docling 2.155.0 | baseline | overall=95.8, passed=1336, total=1394 |
| Docling 2.155.0 | headers_footers | overall=91.6, passed=696, total=760 |
| Docling 2.155.0 | long_tiny_text | overall=84.6, passed=374, total=442 |
| Docling 2.155.0 | multi_column | overall=72.6, passed=642, total=884 |
| Docling 2.155.0 | old_scans | overall=25.3, passed=133, total=526 |
| Docling 2.155.0 | old_scans_math | overall=0.0, passed=0, total=458 |
| Docling 2.155.0 | table_tests | overall=69.8, passed=713, total=1022 |
| Tesseract OCR 5.5.5 | arxiv_math | overall=0.0, passed=1, total=2927 |
| Tesseract OCR 5.5.5 | baseline | overall=99.1, passed=1381, total=1394 |
| Tesseract OCR 5.5.5 | headers_footers | overall=38.9, passed=296, total=760 |
| Tesseract OCR 5.5.5 | long_tiny_text | overall=60.9, passed=269, total=442 |
| Tesseract OCR 5.5.5 | multi_column | overall=53.7, passed=475, total=884 |
| Tesseract OCR 5.5.5 | old_scans | overall=20.5, passed=108, total=526 |
| Tesseract OCR 5.5.5 | old_scans_math | overall=0.0, passed=0, total=458 |
| Tesseract OCR 5.5.5 | table_tests | overall=0.5, passed=5, total=1022 |
| dots.mocr (3B) | arxiv_math | overall=87.0, passed=2546, total=2927 |
| dots.mocr (3B) | baseline | overall=55.9, passed=779, total=1394 |
| dots.mocr (3B) | headers_footers | overall=91.2, passed=693, total=760 |
| dots.mocr (3B) | long_tiny_text | overall=0.0, passed=0, total=442 |
| dots.mocr (3B) | multi_column | overall=0.0, passed=0, total=884 |
| dots.mocr (3B) | old_scans | overall=13.3, passed=70, total=526 |
| dots.mocr (3B) | old_scans_math | overall=0.0, passed=0, total=458 |
| dots.mocr (3B) | table_tests | overall=0.0, passed=0, total=1022 |

### OmniDocBench (`omnidocbench` vv1.6_full)

Headline metric: `overall` (higher is better)

| Model | Status | Overall | Metrics | Pages (OK/Total) |
| --- | --- | --- | --- | --- |
| PaddleOCR-VL-1.6 (0.9B) | finished | 96.15 | formula_cdm=97.56, reading_order_edit_dist=0.13, table_teds=94.79, table_teds_s=97.14, text_edit_dist=0.04 | 1651/1651 |
| OvisOCR3 (0.8B) | finished | 95.82 | formula_cdm=97.06, reading_order_edit_dist=0.12, table_teds=94.13, table_teds_s=96.48, text_edit_dist=0.04 | 1651/1651 |
| Qwen3.5-9B | finished | 86.71 | formula_cdm=93.67, reading_order_edit_dist=0.20, table_teds=77.17, table_teds_s=80.93, text_edit_dist=0.11 | 1646/1651 |
| dots.mocr (3B) | finished | 42.27 | formula_cdm=53.57, reading_order_edit_dist=0.66, table_teds=36.61, table_teds_s=37.57, text_edit_dist=0.63 | 622/1651 |
| Tesseract OCR 5.5.5 | finished | 21.35 | formula_cdm=19.36, reading_order_edit_dist=0.42, table_teds=0.14, table_teds_s=0.17, text_edit_dist=0.55 | 1651/1651 |
| Chandra 2 (chandra-ocr-2) | failed_permanent | — | — | 0/0 |
| DeepSeek-OCR 2 (3B) | failed_permanent | — | — | 0/0 |
| Docling 2.155.0 | failed_permanent | — | — | 0/0 |
| Gemma 4 12B Unified (it) | failed_permanent | — | — | 0/0 |
| GLM-OCR (0.9B) | failed_permanent | — | — | 0/0 |
| Granite Docling V2 2B | failed_permanent | — | — | 0/0 |
| Marker 2.2.0 (Surya 2.5 + Indra) | failed_permanent | — | — | 0/0 |
| MinerU2.5-Pro (2605-1.2B) | failed_permanent | — | — | 0/0 |
| olmOCR 2 (7B-1025-FP8) | failed_permanent | — | — | 0/0 |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | failed_permanent | — | — | 0/0 |
| PP-StructureV3 (PaddleOCR 3.7.0) | failed_permanent | — | — | 0/0 |

#### Breakdown by Document Type

| Model | Doc Type | Metrics |
| --- | --- | --- |
| PaddleOCR-VL-1.6 (0.9B) | PPT2PDF | formula_cdm=98.1718, overall=97.6365, reading_order_edit_dist=0.08250846149215163, table_teds=97.6817, text_edit_dist=0.02943999934643894 |
| PaddleOCR-VL-1.6 (0.9B) | academic_literature | formula_cdm=97.9011, overall=95.9793, reading_order_edit_dist=0.17532755408397174, table_teds=93.2151, text_edit_dist=0.03178296232792551 |
| PaddleOCR-VL-1.6 (0.9B) | book | formula_cdm=96.7974, overall=96.7974, reading_order_edit_dist=0.13072224411658895, table_teds=96.7259, text_edit_dist=0.031311186017358744 |
| PaddleOCR-VL-1.6 (0.9B) | colorful_textbook | formula_cdm=98.2836, overall=95.7571, reading_order_edit_dist=0.09931491741810552, table_teds=96.4105, text_edit_dist=0.0742268877260568 |
| PaddleOCR-VL-1.6 (0.9B) | exam_paper | formula_cdm=98.4994, overall=96.7435, reading_order_edit_dist=0.08109045321803823, table_teds=97.2603, text_edit_dist=0.05529227758293859 |
| PaddleOCR-VL-1.6 (0.9B) | historical_document | formula_cdm=None, overall=None, reading_order_edit_dist=0.23403048564338888, table_teds=None, text_edit_dist=0.07803878804007472 |
| PaddleOCR-VL-1.6 (0.9B) | magazine | formula_cdm=None, overall=None, reading_order_edit_dist=0.09666051539175272, table_teds=93.524, text_edit_dist=0.047354997604117634 |
| PaddleOCR-VL-1.6 (0.9B) | newspaper | formula_cdm=None, overall=None, reading_order_edit_dist=0.1169578009620024, table_teds=81.878, text_edit_dist=0.03970634507038746 |
| PaddleOCR-VL-1.6 (0.9B) | note | formula_cdm=89.9446, overall=93.6934, reading_order_edit_dist=0.08083236452391807, table_teds=94.3338, text_edit_dist=0.03198335018558733 |
| PaddleOCR-VL-1.6 (0.9B) | research_report | formula_cdm=None, overall=None, reading_order_edit_dist=0.3126765983427608, table_teds=94.6164, text_edit_dist=0.006803993678203821 |
| OvisOCR3 (0.8B) | PPT2PDF | formula_cdm=97.269, overall=97.8365, reading_order_edit_dist=0.0780252689808764, table_teds=98.1699, text_edit_dist=0.019294224913208875 |
| OvisOCR3 (0.8B) | academic_literature | formula_cdm=97.5687, overall=95.2189, reading_order_edit_dist=0.16345431725097434, table_teds=91.8262, text_edit_dist=0.037382284627266726 |
| OvisOCR3 (0.8B) | book | formula_cdm=96.5584, overall=96.5818, reading_order_edit_dist=0.12385395544648986, table_teds=96.6463, text_edit_dist=0.03459354221743318 |
| OvisOCR3 (0.8B) | colorful_textbook | formula_cdm=98.2532, overall=95.467, reading_order_edit_dist=0.13259425994111923, table_teds=96.3455, text_edit_dist=0.08197570670693258 |
| OvisOCR3 (0.8B) | exam_paper | formula_cdm=98.4587, overall=97.2829, reading_order_edit_dist=0.07056595230142595, table_teds=98.2702, text_edit_dist=0.048800930388626325 |
| OvisOCR3 (0.8B) | historical_document | formula_cdm=None, overall=None, reading_order_edit_dist=0.18232305329079523, table_teds=None, text_edit_dist=0.02705939854380149 |
| OvisOCR3 (0.8B) | magazine | formula_cdm=None, overall=None, reading_order_edit_dist=0.07718606849539912, table_teds=96.8904, text_edit_dist=0.031238357153683186 |
| OvisOCR3 (0.8B) | newspaper | formula_cdm=None, overall=None, reading_order_edit_dist=0.07624155567061176, table_teds=70.9221, text_edit_dist=0.03695390514676893 |
| OvisOCR3 (0.8B) | note | formula_cdm=77.8718, overall=87.8381, reading_order_edit_dist=0.09905885899475643, table_teds=89.8, text_edit_dist=0.041576559587237195 |
| OvisOCR3 (0.8B) | research_report | formula_cdm=None, overall=None, reading_order_edit_dist=0.3149407987887794, table_teds=94.9307, text_edit_dist=0.005464370539747993 |
| Qwen3.5-9B | PPT2PDF | formula_cdm=98.7618, overall=91.4994, reading_order_edit_dist=0.07230772397054008, table_teds=78.0724, text_edit_dist=0.023358504283107536 |
| Qwen3.5-9B | academic_literature | formula_cdm=97.8092, overall=90.3608, reading_order_edit_dist=0.2005650531106848, table_teds=76.9187, text_edit_dist=0.03645360186070234 |
| Qwen3.5-9B | book | formula_cdm=90.6188, overall=88.7255, reading_order_edit_dist=0.16328648131148774, table_teds=81.6334, text_edit_dist=0.06075630826914549 |
| Qwen3.5-9B | colorful_textbook | formula_cdm=83.6763, overall=79.4307, reading_order_edit_dist=0.19350040324268433, table_teds=72.3678, text_edit_dist=0.17752019758964 |
| Qwen3.5-9B | exam_paper | formula_cdm=94.4751, overall=84.9153, reading_order_edit_dist=0.1748469378675429, table_teds=75.09, text_edit_dist=0.14819008214365065 |
| Qwen3.5-9B | historical_document | formula_cdm=None, overall=None, reading_order_edit_dist=0.5315018315018315, table_teds=None, text_edit_dist=0.49295187171332955 |
| Qwen3.5-9B | magazine | formula_cdm=None, overall=None, reading_order_edit_dist=0.27340612779152335, table_teds=67.6227, text_edit_dist=0.27085803675161696 |
| Qwen3.5-9B | newspaper | formula_cdm=None, overall=None, reading_order_edit_dist=0.3487958555944541, table_teds=63.4659, text_edit_dist=0.16917598803825423 |
| Qwen3.5-9B | note | formula_cdm=94.4131, overall=87.5878, reading_order_edit_dist=0.1395039916829402, table_teds=77.8005, text_edit_dist=0.09450100987620362 |
| Qwen3.5-9B | research_report | formula_cdm=None, overall=None, reading_order_edit_dist=0.3392216773477328, table_teds=78.8, text_edit_dist=0.050313894289673505 |
| dots.mocr (3B) | PPT2PDF | formula_cdm=78.0138, overall=50.34, reading_order_edit_dist=0.5808480364257257, table_teds=29.5016, text_edit_dist=0.5649528808469026 |
| dots.mocr (3B) | academic_literature | formula_cdm=15.2774, overall=29.597, reading_order_edit_dist=0.6190543775680158, table_teds=29.7289, text_edit_dist=0.5621522256202578 |
| dots.mocr (3B) | book | formula_cdm=44.1072, overall=47.3104, reading_order_edit_dist=0.6463000784381859, table_teds=57.8559, text_edit_dist=0.6003195346060662 |
| dots.mocr (3B) | colorful_textbook | formula_cdm=48.1096, overall=56.6014, reading_order_edit_dist=0.4466036964247412, table_teds=65.1074, text_edit_dist=0.434128831570562 |
| dots.mocr (3B) | exam_paper | formula_cdm=85.817, overall=62.5673, reading_order_edit_dist=0.4370213519914885, table_teds=43.8336, text_edit_dist=0.41948647220679036 |
| dots.mocr (3B) | historical_document | formula_cdm=None, overall=None, reading_order_edit_dist=1.0, table_teds=None, text_edit_dist=1.0 |
| dots.mocr (3B) | magazine | formula_cdm=None, overall=None, reading_order_edit_dist=0.7489364830571726, table_teds=42.2903, text_edit_dist=0.7444519333286664 |
| dots.mocr (3B) | newspaper | formula_cdm=None, overall=None, reading_order_edit_dist=1.0, table_teds=0.0, text_edit_dist=1.0 |
| dots.mocr (3B) | note | formula_cdm=0.0, overall=0.0, reading_order_edit_dist=1.0, table_teds=0.0, text_edit_dist=1.0 |
| dots.mocr (3B) | research_report | formula_cdm=None, overall=None, reading_order_edit_dist=0.7197093939784975, table_teds=34.1336, text_edit_dist=0.5923548175390618 |
| Tesseract OCR 5.5.5 | PPT2PDF | formula_cdm=20.3235, overall=22.1072, reading_order_edit_dist=0.21764401642524558, table_teds=0.0, text_edit_dist=0.5400185136775927 |
| Tesseract OCR 5.5.5 | academic_literature | formula_cdm=14.3111, overall=32.5177, reading_order_edit_dist=0.34575516645356885, table_teds=0.0187, text_edit_dist=0.16776697984106237 |
| Tesseract OCR 5.5.5 | book | formula_cdm=16.3257, overall=21.3088, reading_order_edit_dist=0.4311719612463128, table_teds=0.2994, text_edit_dist=0.5269884943327031 |
| Tesseract OCR 5.5.5 | colorful_textbook | formula_cdm=23.0076, overall=19.1802, reading_order_edit_dist=0.46100455231269183, table_teds=0.778, text_edit_dist=0.6624498610053605 |
| Tesseract OCR 5.5.5 | exam_paper | formula_cdm=26.7997, overall=25.3316, reading_order_edit_dist=0.46951657487930054, table_teds=0.3363, text_edit_dist=0.5114108349349012 |
| Tesseract OCR 5.5.5 | historical_document | formula_cdm=None, overall=None, reading_order_edit_dist=0.4034975776911261, table_teds=None, text_edit_dist=0.9980625911361118 |
| Tesseract OCR 5.5.5 | magazine | formula_cdm=None, overall=None, reading_order_edit_dist=0.2736256749786161, table_teds=0.0, text_edit_dist=0.45999454382650806 |
| Tesseract OCR 5.5.5 | newspaper | formula_cdm=None, overall=None, reading_order_edit_dist=0.48905276588023494, table_teds=-0.0652, text_edit_dist=0.5315952245248184 |
| Tesseract OCR 5.5.5 | note | formula_cdm=5.9833, overall=2.6875, reading_order_edit_dist=0.6723127886023814, table_teds=0.0, text_edit_dist=0.9792072990421887 |
| Tesseract OCR 5.5.5 | research_report | formula_cdm=None, overall=None, reading_order_edit_dist=0.5779615269790827, table_teds=0.0, text_edit_dist=0.9459254689599595 |

### READoc (Stratified 130-Doc Sample) (`readoc` v0.1)

Headline metric: `overall` (higher is better)

Output attribution: **READoc (Stratified 130-Doc Sample)** — License: `MIT (MIT (dataset card); underlying arXiv/GitHub PDFs retain original rights)` | License URL: `https://huggingface.co/datasets/lazyc/READoc` | Source: `https://huggingface.co/datasets/lazyc/READoc`

| Model | Status | Overall | Metrics | Pages (OK/Total) |
| --- | --- | --- | --- | --- |
| OvisOCR3 (0.8B) | finished | 52.88 | head_eds=75.35, head_teds=52.88, seg_kt=0.99, table_teds=0.00, text_eds=85.82, text_f1=89.86, word_kt=0.99 | 1311/1311 |
| PaddleOCR-VL-1.6 (0.9B) | finished | 49.91 | head_eds=73.52, head_teds=49.91, seg_kt=0.99, table_teds=0.00, text_eds=80.10, text_f1=88.03, word_kt=0.99 | 1311/1311 |
| dots.mocr (3B) | finished | 42.09 | head_eds=59.93, head_teds=42.09, seg_kt=0.99, table_teds=0.00, text_eds=88.14, text_f1=90.40, word_kt=0.99 | 1310/1311 |
| Qwen3.5-9B | finished | 41.32 | head_eds=66.32, head_teds=41.32, seg_kt=0.99, table_teds=50.99, text_eds=87.34, text_f1=91.33, word_kt=0.99 | 1311/1311 |
| Docling 2.155.0 | finished | 37.51 | head_eds=67.98, head_teds=37.51, seg_kt=0.99, table_teds=50.72, text_eds=84.54, text_f1=84.25, word_kt=0.98 | 1311/1311 |
| Tesseract OCR 5.5.5 | finished | 2.69 | head_eds=3.90, head_teds=2.69, seg_kt=0.98, table_teds=0.00, text_eds=79.84, text_f1=79.04, word_kt=0.98 | 1311/1311 |
| Chandra 2 (chandra-ocr-2) | failed_permanent | — | — | 0/0 |
| DeepSeek-OCR 2 (3B) | failed_permanent | — | — | 0/0 |
| Gemma 4 12B Unified (it) | failed_permanent | — | — | 0/0 |
| GLM-OCR (0.9B) | failed_permanent | — | — | 0/0 |
| Granite Docling V2 2B | failed_permanent | — | — | 0/0 |
| Marker 2.2.0 (Surya 2.5 + Indra) | failed_permanent | — | — | 0/0 |
| MinerU2.5-Pro (2605-1.2B) | failed_permanent | — | — | 0/0 |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | failed_permanent | — | — | 0/0 |
| PP-StructureV3 (PaddleOCR 3.7.0) | failed_permanent | — | — | 0/0 |

#### Breakdown by Document Type

| Model | Doc Type | Metrics |
| --- | --- | --- |
| OvisOCR3 (0.8B) | arxiv | docs=55, head_eds=66.4609, head_teds=42.338, overall=42.338, seg_kt=0.9867, table_teds=0.0, text_eds=83.3967, text_f1=89.4579, word_kt=0.9793 |
| OvisOCR3 (0.8B) | github | docs=75, head_eds=81.863, head_teds=60.6156, overall=60.6156, seg_kt=0.9941, table_teds=None, text_eds=87.5972, text_f1=90.1565, word_kt=0.9937 |
| PaddleOCR-VL-1.6 (0.9B) | arxiv | docs=55, head_eds=65.835, head_teds=48.4213, overall=48.4213, seg_kt=0.9898, table_teds=0.0, text_eds=76.7526, text_f1=87.542, word_kt=0.9804 |
| PaddleOCR-VL-1.6 (0.9B) | github | docs=75, head_eds=79.155, head_teds=50.9941, overall=50.9941, seg_kt=0.9933, table_teds=None, text_eds=82.5591, text_f1=88.3913, word_kt=0.9927 |
| dots.mocr (3B) | arxiv | docs=55, head_eds=34.2116, head_teds=21.5454, overall=21.5454, seg_kt=0.9881, table_teds=0.0, text_eds=84.1166, text_f1=89.0628, word_kt=0.9818 |
| dots.mocr (3B) | github | docs=75, head_eds=78.7825, head_teds=57.1564, overall=57.1564, seg_kt=0.9949, table_teds=None, text_eds=91.0835, text_f1=91.3841, word_kt=0.9937 |
| Qwen3.5-9B | arxiv | docs=55, head_eds=56.5309, head_teds=31.2277, overall=31.2277, seg_kt=0.9779, table_teds=50.9851, text_eds=85.2979, text_f1=90.3118, word_kt=0.9795 |
| Qwen3.5-9B | github | docs=75, head_eds=73.4989, head_teds=48.7286, overall=48.7286, seg_kt=0.9955, table_teds=None, text_eds=88.8337, text_f1=92.0768, word_kt=0.9939 |
| Docling 2.155.0 | arxiv | docs=55, head_eds=61.2066, head_teds=27.3351, overall=27.3351, seg_kt=0.9861, table_teds=50.7236, text_eds=80.6033, text_f1=81.8585, word_kt=0.9736 |
| Docling 2.155.0 | github | docs=75, head_eds=72.9546, head_teds=44.9672, overall=44.9672, seg_kt=0.9915, table_teds=None, text_eds=87.4347, text_f1=86.004, word_kt=0.987 |
| Tesseract OCR 5.5.5 | arxiv | docs=55, head_eds=1.5576, head_teds=0.2472, overall=0.2472, seg_kt=0.9715, table_teds=0.0, text_eds=76.9208, text_f1=75.0405, word_kt=0.9752 |
| Tesseract OCR 5.5.5 | github | docs=75, head_eds=5.6194, head_teds=4.4852, overall=4.4852, seg_kt=0.9825, table_teds=None, text_eds=81.9893, text_f1=81.9712, word_kt=0.9902 |

### Synthetic 5-Page Sample Dataset (`sample` v1)

Headline metric: `overall` (higher is better)

Output attribution: **Synthetic 5-Page Sample Dataset** — License: `CC0-1.0 (Creative Commons Zero v1.0 Universal)` | License URL: `https://creativecommons.org/publicdomain/zero/1.0/` | Source: `datasets/sample/generate.py`

| Model | Status | Overall | Metrics | Pages (OK/Total) |
| --- | --- | --- | --- | --- |
| Qwen3.5-9B | finished | 99.35 | edit_similarity=0.99, pages_nonempty=5, pages_total=5, substring_recall=1.00 | 5/5 |
| Granite Docling V2 2B | finished | 96.87 | edit_similarity=0.96, pages_nonempty=5, pages_total=5, substring_recall=1.00 | 5/5 |
| Gemma 4 12B Unified (it) | finished | 96.64 | edit_similarity=0.98, pages_nonempty=5, pages_total=5, substring_recall=0.93 | 5/5 |
| OvisOCR3 (0.8B) | finished | 92.23 | edit_similarity=0.89, pages_nonempty=5, pages_total=5, substring_recall=1.00 | 5/5 |
| Chandra 2 (chandra-ocr-2) | finished | 91.85 | edit_similarity=0.88, pages_nonempty=5, pages_total=5, substring_recall=1.00 | 5/5 |
| dots.mocr (3B) | finished | 91.58 | edit_similarity=0.88, pages_nonempty=5, pages_total=5, substring_recall=1.00 | 5/5 |
| DeepSeek-OCR 2 (3B) | finished | 90.96 | edit_similarity=0.87, pages_nonempty=5, pages_total=5, substring_recall=1.00 | 5/5 |
| Tesseract OCR 5.5.5 | finished | 90.37 | edit_similarity=0.89, pages_nonempty=5, pages_total=5, substring_recall=0.93 | 5/5 |
| PP-StructureV3 (PaddleOCR 3.7.0) | finished | 89.96 | edit_similarity=0.86, pages_nonempty=5, pages_total=5, substring_recall=1.00 | 5/5 |
| GLM-OCR (0.9B) | finished | 89.00 | edit_similarity=0.87, pages_nonempty=5, pages_total=5, substring_recall=0.93 | 5/5 |
| MinerU2.5-Pro (2605-1.2B) | finished | 88.05 | edit_similarity=0.86, pages_nonempty=5, pages_total=5, substring_recall=0.93 | 5/5 |
| PaddleOCR-VL-1.6 (0.9B) | finished | 87.01 | edit_similarity=0.81, pages_nonempty=5, pages_total=5, substring_recall=1.00 | 5/5 |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | finished | 85.14 | edit_similarity=0.79, pages_nonempty=5, pages_total=5, substring_recall=1.00 | 5/5 |
| Docling 2.155.0 | finished | 82.97 | edit_similarity=0.79, pages_nonempty=5, pages_total=5, substring_recall=0.93 | 5/5 |
| Marker 2.2.0 (Surya 2.5 + Indra) | finished | 82.39 | edit_similarity=0.78, pages_nonempty=5, pages_total=5, substring_recall=0.93 | 5/5 |

#### Breakdown by Document Type

| Model | Doc Type | Metrics |
| --- | --- | --- |
| Qwen3.5-9B | academic_literature | edit_similarity=0.9824, overall=98.7688, pages=1, substring_recall=1.0 |
| Qwen3.5-9B | book | edit_similarity=1.0, overall=100.0, pages=1, substring_recall=1.0 |
| Qwen3.5-9B | newspaper | edit_similarity=1.0, overall=100.0, pages=1, substring_recall=1.0 |
| Qwen3.5-9B | note | edit_similarity=1.0, overall=100.0, pages=1, substring_recall=1.0 |
| Qwen3.5-9B | research_report | edit_similarity=0.9711, overall=97.9783, pages=1, substring_recall=1.0 |
| Granite Docling V2 2B | academic_literature | edit_similarity=0.9196, overall=94.3719, pages=1, substring_recall=1.0 |
| Granite Docling V2 2B | book | edit_similarity=0.9982, overall=99.8754, pages=1, substring_recall=1.0 |
| Granite Docling V2 2B | newspaper | edit_similarity=0.9922, overall=99.4531, pages=1, substring_recall=1.0 |
| Granite Docling V2 2B | note | edit_similarity=0.9851, overall=98.9583, pages=1, substring_recall=1.0 |
| Granite Docling V2 2B | research_report | edit_similarity=0.8816, overall=91.7105, pages=1, substring_recall=1.0 |
| Gemma 4 12B Unified (it) | academic_literature | edit_similarity=0.9724, overall=98.0653, pages=1, substring_recall=1.0 |
| Gemma 4 12B Unified (it) | book | edit_similarity=0.9857, overall=99.0018, pages=1, substring_recall=1.0 |
| Gemma 4 12B Unified (it) | newspaper | edit_similarity=0.9739, overall=98.1723, pages=1, substring_recall=1.0 |
| Gemma 4 12B Unified (it) | note | edit_similarity=0.9852, overall=88.9645, pages=1, substring_recall=0.6667 |
| Gemma 4 12B Unified (it) | research_report | edit_similarity=0.9858, overall=99.0036, pages=1, substring_recall=1.0 |
| OvisOCR3 (0.8B) | academic_literature | edit_similarity=0.985, overall=98.95, pages=1, substring_recall=1.0 |
| OvisOCR3 (0.8B) | book | edit_similarity=0.9947, overall=99.6257, pages=1, substring_recall=1.0 |
| OvisOCR3 (0.8B) | newspaper | edit_similarity=1.0, overall=100.0, pages=1, substring_recall=1.0 |
| OvisOCR3 (0.8B) | note | edit_similarity=1.0, overall=100.0, pages=1, substring_recall=1.0 |
| OvisOCR3 (0.8B) | research_report | edit_similarity=0.4656, overall=62.5891, pages=1, substring_recall=1.0 |
| Chandra 2 (chandra-ocr-2) | academic_literature | edit_similarity=0.9749, overall=98.2412, pages=1, substring_recall=1.0 |
| Chandra 2 (chandra-ocr-2) | book | edit_similarity=0.9894, overall=99.2593, pages=1, substring_recall=1.0 |
| Chandra 2 (chandra-ocr-2) | newspaper | edit_similarity=0.9922, overall=99.4531, pages=1, substring_recall=1.0 |
| Chandra 2 (chandra-ocr-2) | note | edit_similarity=0.997, overall=99.7923, pages=1, substring_recall=1.0 |
| Chandra 2 (chandra-ocr-2) | research_report | edit_similarity=0.4645, overall=62.5118, pages=1, substring_recall=1.0 |
| dots.mocr (3B) | academic_literature | edit_similarity=0.9724, overall=98.0653, pages=1, substring_recall=1.0 |
| dots.mocr (3B) | book | edit_similarity=0.9947, overall=99.6257, pages=1, substring_recall=1.0 |
| dots.mocr (3B) | newspaper | edit_similarity=0.979, overall=98.5302, pages=1, substring_recall=1.0 |
| dots.mocr (3B) | note | edit_similarity=0.994, overall=99.5833, pages=1, substring_recall=1.0 |
| dots.mocr (3B) | research_report | edit_similarity=0.4582, overall=62.0764, pages=1, substring_recall=1.0 |
| DeepSeek-OCR 2 (3B) | academic_literature | edit_similarity=0.907, overall=93.4925, pages=1, substring_recall=1.0 |
| DeepSeek-OCR 2 (3B) | book | edit_similarity=0.9929, overall=99.5018, pages=1, substring_recall=1.0 |
| DeepSeek-OCR 2 (3B) | newspaper | edit_similarity=0.9974, overall=99.8168, pages=1, substring_recall=1.0 |
| DeepSeek-OCR 2 (3B) | note | edit_similarity=0.9851, overall=98.9583, pages=1, substring_recall=1.0 |
| DeepSeek-OCR 2 (3B) | research_report | edit_similarity=0.4719, overall=63.0357, pages=1, substring_recall=1.0 |
| Tesseract OCR 5.5.5 | academic_literature | edit_similarity=0.7764, overall=84.3467, pages=1, substring_recall=1.0 |
| Tesseract OCR 5.5.5 | book | edit_similarity=0.9857, overall=99.0018, pages=1, substring_recall=1.0 |
| Tesseract OCR 5.5.5 | newspaper | edit_similarity=0.9633, overall=97.4278, pages=1, substring_recall=1.0 |
| Tesseract OCR 5.5.5 | note | edit_similarity=0.9821, overall=98.75, pages=1, substring_recall=1.0 |
| Tesseract OCR 5.5.5 | research_report | edit_similarity=0.7473, overall=72.3105, pages=1, substring_recall=0.6667 |
| PP-StructureV3 (PaddleOCR 3.7.0) | academic_literature | edit_similarity=0.9422, overall=95.9548, pages=1, substring_recall=1.0 |
| PP-StructureV3 (PaddleOCR 3.7.0) | book | edit_similarity=0.9911, overall=99.3783, pages=1, substring_recall=1.0 |
| PP-StructureV3 (PaddleOCR 3.7.0) | newspaper | edit_similarity=0.9974, overall=99.8168, pages=1, substring_recall=1.0 |
| PP-StructureV3 (PaddleOCR 3.7.0) | note | edit_similarity=0.9851, overall=98.9583, pages=1, substring_recall=1.0 |
| PP-StructureV3 (PaddleOCR 3.7.0) | research_report | edit_similarity=0.3669, overall=55.6805, pages=1, substring_recall=1.0 |
| GLM-OCR (0.9B) | academic_literature | edit_similarity=0.9161, overall=84.1247, pages=1, substring_recall=0.6667 |
| GLM-OCR (0.9B) | book | edit_similarity=0.9982, overall=99.8754, pages=1, substring_recall=1.0 |
| GLM-OCR (0.9B) | newspaper | edit_similarity=0.9974, overall=99.8168, pages=1, substring_recall=1.0 |
| GLM-OCR (0.9B) | note | edit_similarity=0.9851, overall=98.9583, pages=1, substring_recall=1.0 |
| GLM-OCR (0.9B) | research_report | edit_similarity=0.4602, overall=62.2139, pages=1, substring_recall=1.0 |
| MinerU2.5-Pro (2605-1.2B) | academic_literature | edit_similarity=0.8692, overall=80.8411, pages=1, substring_recall=0.6667 |
| MinerU2.5-Pro (2605-1.2B) | book | edit_similarity=0.9911, overall=99.3761, pages=1, substring_recall=1.0 |
| MinerU2.5-Pro (2605-1.2B) | newspaper | edit_similarity=0.979, overall=98.5302, pages=1, substring_recall=1.0 |
| MinerU2.5-Pro (2605-1.2B) | note | edit_similarity=0.9821, overall=98.75, pages=1, substring_recall=1.0 |
| MinerU2.5-Pro (2605-1.2B) | research_report | edit_similarity=0.4679, overall=62.7506, pages=1, substring_recall=1.0 |
| PaddleOCR-VL-1.6 (0.9B) | academic_literature | edit_similarity=0.9095, overall=93.6683, pages=1, substring_recall=1.0 |
| PaddleOCR-VL-1.6 (0.9B) | book | edit_similarity=0.9947, overall=99.627, pages=1, substring_recall=1.0 |
| PaddleOCR-VL-1.6 (0.9B) | newspaper | edit_similarity=0.9974, overall=99.8168, pages=1, substring_recall=1.0 |
| PaddleOCR-VL-1.6 (0.9B) | note | edit_similarity=0.9851, overall=98.9583, pages=1, substring_recall=1.0 |
| PaddleOCR-VL-1.6 (0.9B) | research_report | edit_similarity=0.1854, overall=42.9794, pages=1, substring_recall=1.0 |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | academic_literature | edit_similarity=0.7789, overall=84.5226, pages=1, substring_recall=1.0 |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | book | edit_similarity=0.9857, overall=99.0018, pages=1, substring_recall=1.0 |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | newspaper | edit_similarity=0.4409, overall=60.8661, pages=1, substring_recall=1.0 |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | note | edit_similarity=0.9821, overall=98.75, pages=1, substring_recall=1.0 |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | research_report | edit_similarity=0.7509, overall=82.5632, pages=1, substring_recall=1.0 |
| Docling 2.155.0 | academic_literature | edit_similarity=0.7412, overall=71.8844, pages=1, substring_recall=0.6667 |
| Docling 2.155.0 | book | edit_similarity=0.8681, overall=90.7665, pages=1, substring_recall=1.0 |
| Docling 2.155.0 | newspaper | edit_similarity=0.4508, overall=61.5544, pages=1, substring_recall=1.0 |
| Docling 2.155.0 | note | edit_similarity=0.9851, overall=98.9583, pages=1, substring_recall=1.0 |
| Docling 2.155.0 | research_report | edit_similarity=0.8816, overall=91.7105, pages=1, substring_recall=1.0 |
| Marker 2.2.0 (Surya 2.5 + Indra) | academic_literature | edit_similarity=0.8015, overall=76.1055, pages=1, substring_recall=0.6667 |
| Marker 2.2.0 (Surya 2.5 + Indra) | book | edit_similarity=0.9929, overall=99.5018, pages=1, substring_recall=1.0 |
| Marker 2.2.0 (Surya 2.5 + Indra) | newspaper | edit_similarity=0.3029, overall=51.2062, pages=1, substring_recall=1.0 |
| Marker 2.2.0 (Surya 2.5 + Indra) | note | edit_similarity=0.9851, overall=98.9583, pages=1, substring_recall=1.0 |
| Marker 2.2.0 (Surya 2.5 + Indra) | research_report | edit_similarity=0.8024, overall=86.1702, pages=1, substring_recall=1.0 |

## 5. Feature Table

> **Known Limit:** Models process one page at a time. For multi-page hierarchy evaluation (READoc), per-page Markdown outputs are joined per document before scoring, so heading levels that depend on earlier pages may be judged harshly.

| Feature | Chandra 2 (chandra-ocr-2) | DeepSeek-OCR 2 (3B) | Docling 2.155.0 | dots.mocr (3B) | Gemma 4 12B Unified (it) | GLM-OCR (0.9B) | Granite Docling V2 2B | Marker 2.2.0 (Surya 2.5 + Indra) | MinerU2.5-Pro (2605-1.2B) | olmOCR 2 (7B-1025-FP8) | OvisOCR3 (0.8B) | PaddleOCR-VL-1.6 (0.9B) | PP-OCRv6 (medium, PaddleOCR 3.7.0) | PP-StructureV3 (PaddleOCR 3.7.0) | Qwen3.5-9B | Tesseract OCR 5.5.5 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Heading Hierarchy | — [measured] | — [measured] | 37.51 [measured] | 42.09 [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | 52.88 [measured] | 49.91 [measured] | — [measured] | — [measured] | 41.32 [measured] | 2.69 [measured] |
| Tables | — [measured] | — [measured] | 69.8 [measured] | 36.61 [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | 94.13 [measured] | 94.79 [measured] | — [measured] | — [measured] | 77.17 [measured] | 0.14 [measured] |
| Formulas | — [measured] | — [measured] | 0.0 [measured] | 53.57 [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | 97.06 [measured] | 97.56 [measured] | — [measured] | — [measured] | 93.67 [measured] | 19.36 [measured] |
| Reading Order | — [measured] | — [measured] | 55.0 [measured] | 42.27 [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | 95.82 [measured] | 96.15 [measured] | — [measured] | — [measured] | 86.71 [measured] | 21.35 [measured] |
| Header & Footer Removal | — [measured] | — [measured] | 91.6 [measured] | 91.2 [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | 20.9 [measured] | 95.9 [measured] | — [measured] | — [measured] | 45.8 [measured] | 38.9 [measured] |
| Handwriting | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] |
| Languages | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] |
| Robustness | 100.0% clean [measured] | 100.0% clean [measured] | 99.9% clean [measured] | 74.0% clean [measured] | 100.0% clean [measured] | 100.0% clean [measured] | 100.0% clean [measured] | 100.0% clean [measured] | 100.0% clean [measured] | 96.3% clean [measured] | 99.6% clean [measured] | 99.9% clean [measured] | 99.3% clean [measured] | 100.0% clean [measured] | 93.8% clean [measured] | 100.0% clean [measured] |
| Layout Detection | — [measured] | — [measured] | — [measured] | 42.27 [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | — [measured] | 95.82 [measured] | 96.15 [measured] | — [measured] | — [measured] | 86.71 [measured] | 21.35 [measured] |
| Bounding Boxes | yes [declared] | yes [declared] | yes [declared] | yes [declared] | no [declared] | yes [declared] | yes [declared] | yes [declared] | yes [declared] | no [declared] | yes [declared] | yes [declared] | yes [declared] | yes [declared] | no [declared] | yes [declared] |
| Figures & Charts | yes [declared] | yes [declared] | partial [declared] | yes [declared] | partial [declared] | yes [declared] | yes [declared] | yes [declared] | yes [declared] | no [declared] | yes [declared] | yes [declared] | no [declared] | yes [declared] | partial [declared] | no [declared] |
| Forms | yes [declared] | partial [declared] | partial [declared] | yes [declared] | partial [declared] | yes [declared] | yes [declared] | yes [declared] | yes [declared] | partial [declared] | yes [declared] | yes [declared] | partial [declared] | yes [declared] | partial [declared] | partial [declared] |
| License | Apache-2.0 [declared] | Apache-2.0 [declared] | MIT [declared] | MIT [declared] | Apache-2.0 [declared] | MIT [declared] | Apache-2.0 [declared] | Apache-2.0 [declared] | Apache-2.0 [declared] | Apache-2.0 [declared] | Apache-2.0 [declared] | Apache-2.0 [declared] | Apache-2.0 [declared] | Apache-2.0 [declared] | Apache-2.0 [declared] | Apache-2.0 [declared] |
| Commercial Use | restricted [declared] | yes [declared] | yes [declared] | yes [declared] | yes [declared] | yes [declared] | yes [declared] | restricted [declared] | yes [declared] | yes [declared] | yes [declared] | yes [declared] | yes [declared] | yes [declared] | yes [declared] | yes [declared] |
| Min GPU Memory (GB) | 14.0 [declared] | 10.0 [declared] | 0.0 [declared] | 8.0 [declared] | 24.0 [declared] | 6.0 [declared] | 6.0 [declared] | 4.0 [declared] | 6.0 [declared] | 12.0 [declared] | 4.0 [declared] | 6.0 [declared] | 0.0 [declared] | 0.0 [declared] | 24.0 [declared] | 0.0 [declared] |
| Output Formats | markdown, html, chunks [declared] | markdown [declared] | markdown, json, html, doctags [declared] | markdown, json [declared] | markdown [declared] | markdown, json [declared] | markdown, doctags, json [declared] | markdown, json, html, chunks [declared] | markdown, json [declared] | markdown [declared] | markdown, json [declared] | markdown, json [declared] | markdown, json [declared] | markdown, json [declared] | markdown [declared] | txt, tsv, hocr [declared] |
| Serving Engine | vllm-serve [declared] | transformers [declared] | docling-sdk [declared] | vllm-serve [declared] | vllm-serve [declared] | glmocr-vllm [declared] | vllm-serve [declared] | marker-cli [declared] | vllm-engine [declared] | vllm-serve [declared] | vllm-engine [declared] | paddleocr-vllm [declared] | paddleocr-cpu [declared] | paddleocr-structure [declared] | vllm-serve [declared] | tesseract-cli [declared] |

## 6. Robustness

| Model | Test Kind | Target | Status | Total | Succeeded | Failed | Cut-off | Looped | Failed Rate | CPU-Bound | Failure Reason |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Chandra 2 (chandra-ocr-2) | accuracy | olmocr_bench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | timeout_exceeded: Timed out waiting for vllm serve |
| Chandra 2 (chandra-ocr-2) | accuracy | omnidocbench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | timeout_exceeded: Timed out waiting for vllm serve |
| Chandra 2 (chandra-ocr-2) | accuracy | readoc | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | timeout_exceeded: Timed out waiting for vllm serve |
| Chandra 2 (chandra-ocr-2) | accuracy | sample | finished | 5 | 5 | 0 | 0 | 0 | 0.00% | no | — |
| DeepSeek-OCR 2 (3B) | accuracy | olmocr_bench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| DeepSeek-OCR 2 (3B) | accuracy | omnidocbench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| DeepSeek-OCR 2 (3B) | accuracy | readoc | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| DeepSeek-OCR 2 (3B) | accuracy | sample | finished | 5 | 5 | 0 | 0 | 0 | 0.00% | no | — |
| Docling 2.155.0 | accuracy | olmocr_bench | finished | 1403 | 1400 | 3 | 0 | 0 | 0.21% | no | — |
| Docling 2.155.0 | accuracy | omnidocbench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | timeout_exceeded: Test failed on attempt 2 (exit 137) |
| Docling 2.155.0 | accuracy | readoc | finished | 1311 | 1311 | 0 | 0 | 1 | 0.00% | no | — |
| Docling 2.155.0 | accuracy | sample | finished | 5 | 5 | 0 | 0 | 0 | 0.00% | no | — |
| dots.mocr (3B) | accuracy | olmocr_bench | finished | 1403 | 788 | 615 | 0 | 0 | 43.83% | no | — |
| dots.mocr (3B) | accuracy | omnidocbench | finished | 1651 | 622 | 1029 | 0 | 0 | 62.33% | no | — |
| dots.mocr (3B) | accuracy | readoc | finished | 1311 | 1310 | 1 | 0 | 0 | 0.08% | no | — |
| dots.mocr (3B) | accuracy | sample | finished | 5 | 5 | 0 | 0 | 0 | 0.00% | no | — |
| Gemma 4 12B Unified (it) | accuracy | olmocr_bench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| Gemma 4 12B Unified (it) | accuracy | omnidocbench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| Gemma 4 12B Unified (it) | accuracy | readoc | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| Gemma 4 12B Unified (it) | accuracy | sample | finished | 5 | 5 | 0 | 0 | 0 | 0.00% | no | — |
| GLM-OCR (0.9B) | accuracy | olmocr_bench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| GLM-OCR (0.9B) | accuracy | omnidocbench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| GLM-OCR (0.9B) | accuracy | readoc | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| GLM-OCR (0.9B) | accuracy | sample | finished | 5 | 5 | 0 | 0 | 0 | 0.00% | no | — |
| Granite Docling V2 2B | accuracy | olmocr_bench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| Granite Docling V2 2B | accuracy | omnidocbench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| Granite Docling V2 2B | accuracy | readoc | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| Granite Docling V2 2B | accuracy | sample | finished | 5 | 5 | 0 | 0 | 0 | 0.00% | no | — |
| Marker 2.2.0 (Surya 2.5 + Indra) | accuracy | olmocr_bench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| Marker 2.2.0 (Surya 2.5 + Indra) | accuracy | omnidocbench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| Marker 2.2.0 (Surya 2.5 + Indra) | accuracy | readoc | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| Marker 2.2.0 (Surya 2.5 + Indra) | accuracy | sample | finished | 5 | 5 | 0 | 0 | 0 | 0.00% | no | — |
| MinerU2.5-Pro (2605-1.2B) | accuracy | olmocr_bench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| MinerU2.5-Pro (2605-1.2B) | accuracy | omnidocbench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| MinerU2.5-Pro (2605-1.2B) | accuracy | readoc | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| MinerU2.5-Pro (2605-1.2B) | accuracy | sample | finished | 5 | 5 | 0 | 0 | 0 | 0.00% | no | — |
| olmOCR 2 (7B-1025-FP8) | accuracy | omnidocbench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | timeout_exceeded: Test failed on attempt 2 (exit 137) |
| OvisOCR3 (0.8B) | accuracy | olmocr_bench | finished | 1403 | 1403 | 0 | 8 | 0 | 0.00% | no | — |
| OvisOCR3 (0.8B) | accuracy | omnidocbench | finished | 1651 | 1651 | 0 | 8 | 0 | 0.00% | no | — |
| OvisOCR3 (0.8B) | accuracy | readoc | finished | 1311 | 1311 | 0 | 0 | 0 | 0.00% | no | — |
| OvisOCR3 (0.8B) | accuracy | sample | finished | 5 | 5 | 0 | 0 | 0 | 0.00% | no | — |
| PaddleOCR-VL-1.6 (0.9B) | accuracy | olmocr_bench | finished | 1403 | 1403 | 0 | 0 | 0 | 0.00% | no | — |
| PaddleOCR-VL-1.6 (0.9B) | accuracy | omnidocbench | finished | 1651 | 1651 | 0 | 0 | 1 | 0.00% | no | — |
| PaddleOCR-VL-1.6 (0.9B) | accuracy | readoc | finished | 1311 | 1311 | 0 | 0 | 0 | 0.00% | no | — |
| PaddleOCR-VL-1.6 (0.9B) | accuracy | sample | finished | 5 | 5 | 0 | 0 | 0 | 0.00% | no | — |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | accuracy | olmocr_bench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | timeout_exceeded: Test failed on attempt 2 (exit 124) |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | accuracy | omnidocbench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | timeout_exceeded: Test failed on attempt 2 (exit 124) |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | accuracy | readoc | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | timeout_exceeded: Test failed on attempt 2 (exit 124) |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | accuracy | sample | finished | 5 | 5 | 0 | 0 | 0 | 0.00% | no | — |
| PP-StructureV3 (PaddleOCR 3.7.0) | accuracy | olmocr_bench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Warmup failed |
| PP-StructureV3 (PaddleOCR 3.7.0) | accuracy | omnidocbench | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Warmup failed |
| PP-StructureV3 (PaddleOCR 3.7.0) | accuracy | readoc | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Warmup failed |
| PP-StructureV3 (PaddleOCR 3.7.0) | accuracy | sample | finished | 5 | 5 | 0 | 0 | 0 | 0.00% | no | — |
| Qwen3.5-9B | accuracy | olmocr_bench | finished | 1403 | 1391 | 12 | 107 | 0 | 0.86% | no | — |
| Qwen3.5-9B | accuracy | omnidocbench | finished | 1651 | 1646 | 5 | 114 | 0 | 0.30% | no | — |
| Qwen3.5-9B | accuracy | readoc | finished | 1311 | 1311 | 0 | 11 | 0 | 0.00% | no | — |
| Qwen3.5-9B | accuracy | sample | finished | 5 | 5 | 0 | 0 | 0 | 0.00% | no | — |
| Tesseract OCR 5.5.5 | accuracy | olmocr_bench | finished | 1403 | 1403 | 0 | 0 | 0 | 0.00% | no | — |
| Tesseract OCR 5.5.5 | accuracy | omnidocbench | finished | 1651 | 1651 | 0 | 0 | 0 | 0.00% | no | — |
| Tesseract OCR 5.5.5 | accuracy | readoc | finished | 1311 | 1311 | 0 | 0 | 0 | 0.00% | no | — |
| Tesseract OCR 5.5.5 | accuracy | sample | finished | 5 | 5 | 0 | 0 | 0 | 0.00% | no | — |
| Chandra 2 (chandra-ocr-2) | speed | l4 | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | timeout_exceeded: Timed out waiting for vllm serve |
| Chandra 2 (chandra-ocr-2) | speed | rtxpro6000 | finished | 265 | 265 | 0 | 0 | 0 | 0.00% | no | — |
| DeepSeek-OCR 2 (3B) | speed | l4 | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| DeepSeek-OCR 2 (3B) | speed | rtxpro6000 | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| Docling 2.155.0 | speed | cpu16 | finished | 968 | 968 | 0 | 0 | 0 | 0.00% | no | — |
| Docling 2.155.0 | speed | l4 | finished | 528 | 528 | 0 | 0 | 0 | 0.00% | YES | — |
| Docling 2.155.0 | speed | rtxpro6000 | finished | 1500 | 1497 | 3 | 0 | 0 | 0.20% | no | — |
| dots.mocr (3B) | speed | l4 | finished | 512 | 502 | 10 | 0 | 0 | 1.95% | no | — |
| dots.mocr (3B) | speed | rtxpro6000 | finished | 1500 | 1500 | 0 | 7 | 0 | 0.00% | no | — |
| Gemma 4 12B Unified (it) | speed | rtxpro6000 | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| GLM-OCR (0.9B) | speed | l4 | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| GLM-OCR (0.9B) | speed | rtxpro6000 | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| Granite Docling V2 2B | speed | l4 | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| Granite Docling V2 2B | speed | rtxpro6000 | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| Marker 2.2.0 (Surya 2.5 + Indra) | speed | cpu16 | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| Marker 2.2.0 (Surya 2.5 + Indra) | speed | l4 | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| Marker 2.2.0 (Surya 2.5 + Indra) | speed | rtxpro6000 | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| MinerU2.5-Pro (2605-1.2B) | speed | l4 | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| MinerU2.5-Pro (2605-1.2B) | speed | rtxpro6000 | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| olmOCR 2 (7B-1025-FP8) | speed | l4 | finished | 448 | 444 | 4 | 0 | 0 | 0.89% | no | — |
| olmOCR 2 (7B-1025-FP8) | speed | rtxpro6000 | finished | 1344 | 1344 | 0 | 62 | 0 | 0.00% | no | — |
| OvisOCR3 (0.8B) | speed | l4 | finished | 960 | 960 | 0 | 3 | 0 | 0.00% | no | — |
| OvisOCR3 (0.8B) | speed | rtxpro6000 | finished | 1500 | 1500 | 0 | 9 | 0 | 0.00% | no | — |
| PaddleOCR-VL-1.6 (0.9B) | speed | l4 | finished | 672 | 672 | 0 | 0 | 2 | 0.00% | no | — |
| PaddleOCR-VL-1.6 (0.9B) | speed | rtxpro6000 | finished | 1500 | 1500 | 0 | 0 | 1 | 0.00% | no | — |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | speed | cpu16 | finished | 128 | 127 | 1 | 0 | 0 | 0.78% | no | — |
| PP-StructureV3 (PaddleOCR 3.7.0) | speed | cpu16 | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Warmup failed |
| Qwen3.5-9B | speed | l4 | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | timeout_exceeded: Timed out waiting for vllm serve |
| Qwen3.5-9B | speed | rtxpro6000 | finished | 880 | 877 | 3 | 73 | 0 | 0.34% | no | — |
| Tesseract OCR 5.5.5 | speed | cpu16 | finished | 2500 | 2500 | 0 | 0 | 0 | 0.00% | no | — |
| Chandra 2 (chandra-ocr-2) | probe | probes | finished | 3 | 3 | 0 | 0 | 0 | 0.00% | no | — |
| DeepSeek-OCR 2 (3B) | probe | probes | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| Docling 2.155.0 | probe | probes | finished | 3 | 3 | 0 | 0 | 0 | 0.00% | no | — |
| dots.mocr (3B) | probe | probes | finished | 3 | 3 | 0 | 0 | 0 | 0.00% | no | — |
| Gemma 4 12B Unified (it) | probe | probes | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| GLM-OCR (0.9B) | probe | probes | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| Granite Docling V2 2B | probe | probes | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | crashed: vllm serve exited early with status 1 |
| Marker 2.2.0 (Surya 2.5 + Indra) | probe | probes | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| MinerU2.5-Pro (2605-1.2B) | probe | probes | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Adapter load failed |
| olmOCR 2 (7B-1025-FP8) | probe | probes | finished | 3 | 3 | 0 | 0 | 0 | 0.00% | no | — |
| OvisOCR3 (0.8B) | probe | probes | finished | 3 | 3 | 0 | 0 | 0 | 0.00% | no | — |
| PaddleOCR-VL-1.6 (0.9B) | probe | probes | finished | 3 | 3 | 0 | 0 | 0 | 0.00% | no | — |
| PP-OCRv6 (medium, PaddleOCR 3.7.0) | probe | probes | finished | 3 | 3 | 0 | 0 | 0 | 0.00% | no | — |
| PP-StructureV3 (PaddleOCR 3.7.0) | probe | probes | failed_permanent | 0 | 0 | 0 | 0 | 0 | 0.00% | no | model_error: Warmup failed |
| Qwen3.5-9B | probe | probes | finished | 3 | 3 | 0 | 0 | 0 | 0.00% | no | — |
| Tesseract OCR 5.5.5 | probe | probes | finished | 3 | 3 | 0 | 0 | 0 | 0.00% | no | — |

## 7. Examples

_No redistributable failure or sample examples available in this report._

## 8. Method

- **Harness version:** `1`
- **Results date:** `2026-12-08`
- **Price date & reference region:** `2026-12-02` (`us-central1`)

### Machine Shapes

| Shape | Machine Type | vCPUs | RAM | GPU | Provisioning |
| --- | --- | --- | --- | --- | --- |
| a100_40gb | a2-highgpu-1g | 12 | 85.0 GB | 1x nvidia-a100-40gb (40 GB) | flex_start, spot |
| cpu16 | c4-standard-16 | 16 | 60.0 GB | None | spot |
| l4 | g2-standard-8 | 8 | 32.0 GB | 1x nvidia-l4 (24 GB) | flex_start, spot |
| rtxpro6000 | g4-standard-48 | 48 | 180.0 GB | 1x nvidia-rtx-pro-6000 (96 GB) | flex_start, spot |

### Datasets

| Dataset | Version | Wave | Pages | License | Redistribute Outputs | Redistribute Images |
| --- | --- | --- | --- | --- | --- | --- |
| bressay | zenodo_11637681 | 2 | 1000 | CC-BY-4.0 | yes | no |
| mdpbench | public_2720 | 2 | 2720 | Apache-2.0 | yes | no |
| olmocr_bench | 2025.02 | 1 | 1403 | ODC-BY-1.0 | yes | no |
| omnidocbench | v1.6_full | 1 | 1651 | NOASSERTION | no | no |
| portuguese | 2024_camara_401 | 2 | 401 | CC0-1.0 | no | no |
| probes | 1 | 1 | 3 | CC0-1.0 | yes | yes |
| readoc | 0.1 | 1 | 1311 | MIT | yes | no |
| sample | 1 | 1 | 5 | CC0-1.0 | yes | yes |

### Published Output Attribution

| Dataset | License SPDX | License Name | License URL | Source URL |
| --- | --- | --- | --- | --- |
| BRESSAY Handwritten Brazilian Portuguese Essays | CC-BY-4.0 | CC BY 4.0 (Zenodo record; embedded README notes non-commercial research and teaching) | https://zenodo.org/records/11637681 | https://zenodo.org/records/11637681 |
| MDPBench (Public Multilingual Split) | Apache-2.0 | Apache-2.0 (HF dataset card); underlying documents retain original rights | https://huggingface.co/datasets/Delores-Lin/MDPBench | https://huggingface.co/datasets/Delores-Lin/MDPBench |
| olmOCR-bench | ODC-BY-1.0 | Open Data Commons Attribution License v1.0 (database); underlying PDFs retain original rights | https://huggingface.co/datasets/allenai/olmOCR-bench | https://huggingface.co/datasets/allenai/olmOCR-bench |
| Synthetic Capability Probe Pages | CC0-1.0 | Creative Commons Zero v1.0 Universal | https://creativecommons.org/publicdomain/zero/1.0/ | datasets/probes/generate.py |
| READoc (Stratified 130-Doc Sample) | MIT | MIT (dataset card); underlying arXiv/GitHub PDFs retain original rights | https://huggingface.co/datasets/lazyc/READoc | https://huggingface.co/datasets/lazyc/READoc |
| Synthetic 5-Page Sample Dataset | CC0-1.0 | Creative Commons Zero v1.0 Universal | https://creativecommons.org/publicdomain/zero/1.0/ | datasets/sample/generate.py |

### Known Limits

- Models process one page at a time. For multi-page hierarchy evaluation (READoc), per-page Markdown outputs are joined per document before scoring, so heading levels that depend on earlier pages may be judged harshly.
- Portuguese custom set measures clean 200 DPI renders of born-digital PDFs rather than real camera/scanner captures and reports text accuracy only.
- Managed cloud APIs and embedded PDF text extraction are excluded; every page is rendered to an image.

### Reproduce

````bash
./bench run --local
./bench plan
./bench report
````
