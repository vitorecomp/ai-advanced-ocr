"""Standalone CLI entry point for building and serving the static site."""

import argparse
import sys
from pathlib import Path

from ocrbench.errors import BenchError
from ocrbench.site.builder import build_site
from ocrbench.site.server import serve_site


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m ocrbench.site",
        description="Build and optionally serve the static OCR benchmark website.",
    )
    parser.add_argument(
        "--data-json",
        default="reports/latest/data.json",
        help="Path to canonical report data.json (default: reports/latest/data.json)",
    )
    parser.add_argument(
        "--site-dir",
        default="site",
        help="Path to site templates and static assets (default: site)",
    )
    parser.add_argument(
        "--output-dir",
        default="_site",
        help="Output directory for generated static files (default: _site)",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="Serve the generated site locally on 127.0.0.1 after building",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Local preview port when --serve is set (default: 8000)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Build static site and optionally launch local preview server."""
    args = _build_parser().parse_args(argv)
    try:
        out_dir = build_site(
            data_json_path=Path(args.data_json),
            site_dir=Path(args.site_dir),
            output_dir=Path(args.output_dir),
        )
        print(f"Built static site at {out_dir}")
        if args.serve:
            serve_site(output_dir=out_dir, port=args.port)
        return 0
    except BenchError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
