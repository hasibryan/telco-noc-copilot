"""Keep test files next to the project, not on the system drive, and delete them afterwards."""
import os
import shutil
import tempfile
from pathlib import Path


def pytest_configure(config):
    # One folder per process, so that test files can run in parallel.
    data = Path(__file__).parent / "data"
    data.mkdir(exist_ok=True)
    folder = tempfile.mkdtemp(prefix="pytest-", dir=data)
    os.environ["TEMP"] = os.environ["TMP"] = os.environ["TMPDIR"] = tempfile.tempdir = folder


def pytest_unconfigure(config):
    # Chroma keeps its files open on Windows, so test_rag.py leaves a small folder. Safe to delete.
    shutil.rmtree(tempfile.tempdir, ignore_errors=True)
