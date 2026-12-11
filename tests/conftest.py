"""Run the tests against this repository's python/ directory, not an installed copy."""
import os
import sys

PYDIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'python')
if PYDIR not in sys.path:
    sys.path.insert(0, PYDIR)
