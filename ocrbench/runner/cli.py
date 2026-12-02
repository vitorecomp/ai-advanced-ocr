"""CLI entrypoint for ocrbench-runner inside model containers."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ocrbench.runner.engine import run_benchmark


def build_parser() -> argparse.ArgumentParser:
    """Build the ocrbench-runner CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="ocrbench-runner",
        description="Execute an OCR benchmark model adapter under the container contract.",
    )
    parser.add_argument(
        "--mode",
        required=True,
        choices=["accuracy", "speed", "probe"],
        help="Execution mode: accuracy, speed, or probe.",
    )
    parser.add_argument(
        "--input-dir",
        required=True,
        type=Path,
        help="Read-only directory containing manifest.json and pages/.",
    )
    parser.add_argument(
        "--output-dir",
        required=True,
        type=Path,
        help="Writable output directory for pages/, boxes/, timings.jsonl, and run_meta.json.",
    )
    parser.add_argument(
        "--model-config",
        required=True,
        type=Path,
        help="Path to mounted runtime model_config.json.",
    )
    parser.add_argument(
        "--weights-dir",
        type=Path,
        default=None,
        help="Optional read-only directory containing host-staged model weights.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run ocrbench-runner and return contract exit code (0, 1, or 2)."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return run_benchmark(
            mode=args.mode,
            input_dir=args.input_dir,
            output_dir=args.output_dir,
            model_config_path=args.model_config,
            weights_dir=args.weights_dir,
        )
    except Exception as exc:
        print(f"ocrbench-runner transient error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
