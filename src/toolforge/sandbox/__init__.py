"""Validation sandbox.

Phase 3 of the build: run a piece of generated tool code in an isolated
environment and report whether it works. `validate_code` is the single public
entry point — if the sandbox is ever swapped (Docker, subprocess), only the
implementation behind this function changes.
"""

from toolforge.sandbox.workbench import forbidden_import, validate_code

__all__ = ["validate_code", "forbidden_import"]
