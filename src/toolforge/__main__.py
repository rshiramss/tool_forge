"""Enables `python -m toolforge "<request>"`."""

import sys

from toolforge.cli import main

if __name__ == "__main__":
    sys.exit(main())
