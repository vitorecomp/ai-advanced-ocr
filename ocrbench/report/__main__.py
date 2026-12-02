"""CLI entry point for `python -m ocrbench.report --help`."""

import argparse
import sys
from pathlib import Path

from ocrbench.errors import BenchError
from ocrbench.pricing import find_latest_price_file
from ocrbench.report import build_report


def main(argv: list[str] | None = None) -> int:
    """Build data.json, SVG charts, and Markdown report from CLI flags."""
    parser = argparse.ArgumentParser(
        prog="python -m ocrbench.report",
        description="Build canonical data.json, SVG charts, and report.md.",
    )
    parser.add_argument("--repo-root", default=".", help="Repository root directory")
    parser.add_argument("--results-dir", help="Results directory (default <repo>/results)")
    parser.add_argument("--price-file", help="Path to GCP price YAML file")
    parser.add_argument("--output-dir", help="Output directory (default <repo>/reports/latest)")
    parser.add_argument("--region", help="Override reference pricing region")
    args = parser.parse_args(argv)

    try:
        repo_root = Path(args.repo_root).resolve()
        results_dir = Path(args.results_dir) if args.results_dir else (repo_root / "results")
        price_file = (
            Path(args.price_file)
            if args.price_file
            else find_latest_price_file(repo_root / "pricing" / "gcp")
        )
        output_dir = (
            Path(args.output_dir) if args.output_dir else (repo_root / "reports" / "latest")
        )
        out_json = build_report(
            repo_root=repo_root,
            results_dir=results_dir,
            price_file=price_file,
            output_dir=output_dir,
            region=args.region,
        )
    except BenchError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(out_json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
