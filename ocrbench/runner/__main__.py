"""Allow running `python -m ocrbench.runner` inside containers."""

from ocrbench.runner.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
