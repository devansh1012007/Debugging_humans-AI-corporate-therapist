"""Tests for the standalone AI service.

``AI+RAG`` is not a valid Python package name, so both the service directory
and the repository root are put on the import path explicitly.  Run them with::

    python -m unittest discover -s "AI+RAG/tests" -t "AI+RAG"
"""

import sys
from pathlib import Path

SERVICE_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = SERVICE_DIR.parent

for _path in (str(SERVICE_DIR), str(REPO_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)
