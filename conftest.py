"""Pytest bootstrap.

Adds ``src`` to the import path so ``import toolforge`` works during tests even
before the package is installed with ``pip install -r requirements.txt``.
"""

import sys
from pathlib import Path

_SRC = Path(__file__).parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
