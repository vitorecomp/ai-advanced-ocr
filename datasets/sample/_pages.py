"""Synthetic five-page specifications and ground-truth markdown for local tests."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SamplePageSpec:
    """Definition of one synthetic sample page."""

    page_id: str
    doc_id: str
    page_index: int
    doc_type: str
    latex_body: str
    expected_markdown: str
    required_substrings: tuple[str, ...]


PAGES: tuple[SamplePageSpec, ...] = (
    SamplePageSpec(
        page_id="sample_01",
        doc_id="sample_book_01",
        page_index=1,
        doc_type="book",
        latex_body=r"""
\section*{Chapter 1: Document Parsing}
Optical character recognition converts rendered document pages into structured
plain text and Markdown. Reliable evaluation separates image rendering from
text extraction.

\subsection*{1.1 Core Principles}
Every test page is rendered to a raster image before any model inspects it.
This ensures all systems perform visual recognition rather than reading
embedded text streams.

\begin{itemize}
\item Deterministic page manifests track file hashes.
\item Failed pages produce empty files and are never omitted.
\item Official scorers remain pinned to exact source commits.
\end{itemize}
""",
        expected_markdown=(
            "# Chapter 1: Document Parsing\n\n"
            "Optical character recognition converts rendered document pages into structured "
            "plain text and Markdown. Reliable evaluation separates image rendering from "
            "text extraction.\n\n"
            "## 1.1 Core Principles\n\n"
            "Every test page is rendered to a raster image before any model inspects it. "
            "This ensures all systems perform visual recognition rather than reading "
            "embedded text streams.\n\n"
            "- Deterministic page manifests track file hashes.\n"
            "- Failed pages produce empty files and are never omitted.\n"
            "- Official scorers remain pinned to exact source commits.\n"
        ),
        required_substrings=(
            "Chapter 1: Document Parsing",
            "1.1 Core Principles",
            "Deterministic page manifests",
        ),
    ),
    SamplePageSpec(
        page_id="sample_02",
        doc_id="sample_paper_01",
        page_index=1,
        doc_type="academic_literature",
        latex_body=r"""
\section*{Measuring Throughput and Cost}
We model steady-state batch throughput $R$ in pages per second and machine hourly price $P$ in USD.

\subsection*{Cost Formulation}
The steady-state cost per thousand pages is given by:
\[
C_{1000} = \frac{P}{R \times 3600} \times 1000
\]
For a finite batch of $N$ pages with startup overhead $S$, total job cost satisfies:
\[
C_{\mathrm{job}}(N) = P \cdot \frac{S + N / R}{3600}
\]
""",
        expected_markdown=(
            "# Measuring Throughput and Cost\n\n"
            "We model steady-state batch throughput $R$ in pages per second and machine "
            "hourly price $P$ in USD.\n\n"
            "## Cost Formulation\n\n"
            "The steady-state cost per thousand pages is given by:\n\n"
            "$$C_{1000} = \\frac{P}{R \\times 3600} \\times 1000$$\n\n"
            "For a finite batch of $N$ pages with startup overhead $S$, "
            "total job cost satisfies:\n\n"
            "$$C_{\\mathrm{job}}(N) = P \\cdot \\frac{S + N / R}{3600}$$\n"
        ),
        required_substrings=(
            "Measuring Throughput and Cost",
            "Cost Formulation",
            "3600",
        ),
    ),
    SamplePageSpec(
        page_id="sample_03",
        doc_id="sample_report_01",
        page_index=1,
        doc_type="research_report",
        latex_body=r"""
\section*{Quarterly Synthetic Summary}
Table 1 reports synthetic baseline measurements across three fictional hardware shapes.

\begin{center}
\begin{tabular}{lrrr}
\toprule
Shape & Pages/s & Cost/1k (USD) & Score \\
\midrule
cpu16 & 0.85 & 0.24 & 78.4 \\
l4 & 4.20 & 0.06 & 91.2 \\
large & 9.60 & 0.08 & 93.8 \\
\bottomrule
\end{tabular}
\end{center}
""",
        expected_markdown=(
            "# Quarterly Synthetic Summary\n\n"
            "Table 1 reports synthetic baseline measurements across three "
            "fictional hardware shapes.\n\n"
            "| Shape | Pages/s | Cost/1k (USD) | Score |\n"
            "| --- | --- | --- | --- |\n"
            "| cpu16 | 0.85 | 0.24 | 78.4 |\n"
            "| l4 | 4.20 | 0.06 | 91.2 |\n"
            "| large | 9.60 | 0.08 | 93.8 |\n"
        ),
        required_substrings=(
            "Quarterly Synthetic Summary",
            "cpu16",
            "91.2",
        ),
    ),
    SamplePageSpec(
        page_id="sample_04",
        doc_id="sample_news_01",
        page_index=1,
        doc_type="newspaper",
        latex_body=r"""
\section*{Daily Synthetic Gazette}
\begin{multicols}{2}
\subsection*{Left Column Report}
Regional transit ridership rose by twelve percent during the spring quarter
following timetable updates and new electric bus routes across downtown
corridors.

\columnbreak
\subsection*{Right Column Notes}
Municipal archives completed digitization of forty thousand public ledger
pages using standardized 200 DPI scanning profiles for long-term
preservation.
\end{multicols}
""",
        expected_markdown=(
            "# Daily Synthetic Gazette\n\n"
            "## Left Column Report\n\n"
            "Regional transit ridership rose by twelve percent during the spring quarter "
            "following timetable updates and new electric bus routes across downtown corridors.\n\n"
            "## Right Column Notes\n\n"
            "Municipal archives completed digitization of forty thousand public ledger pages "
            "using standardized 200 DPI scanning profiles for long-term preservation.\n"
        ),
        required_substrings=(
            "Daily Synthetic Gazette",
            "Left Column Report",
            "Right Column Notes",
        ),
    ),
    SamplePageSpec(
        page_id="sample_05",
        doc_id="sample_note_01",
        page_index=1,
        doc_type="note",
        latex_body=r"""
\section*{Lab Checklist: Calibration Run}
\begin{enumerate}
\item Verify SHA-256 checksums for all downloaded archives.
\item Confirm image dimensions match the manifest specification.
\item Record median and 95th percentile single-page latency.
\end{enumerate}

\textbf{Observation:} Consistent image resolution prevents unexpected variance
between pipeline parsers and vision-language models.
""",
        expected_markdown=(
            "# Lab Checklist: Calibration Run\n\n"
            "1. Verify SHA-256 checksums for all downloaded archives.\n"
            "2. Confirm image dimensions match the manifest specification.\n"
            "3. Record median and 95th percentile single-page latency.\n\n"
            "**Observation:** Consistent image resolution prevents unexpected variance "
            "between pipeline parsers and vision-language models.\n"
        ),
        required_substrings=(
            "Lab Checklist: Calibration Run",
            "SHA-256 checksums",
            "95th percentile",
        ),
    ),
)
