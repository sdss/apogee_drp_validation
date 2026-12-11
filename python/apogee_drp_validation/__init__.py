"""Validation harness for the APOGEE DRP: run stages in a private sandbox (private tree, private
Postgres, guarded side effects) and compare their products with a reference reduction.

Entry point: ``bin/apvalidate``. Design: docs/HARNESS_DESIGN.md; usage: README.md (repository root).
"""

__version__ = '0.1.0.dev0'
