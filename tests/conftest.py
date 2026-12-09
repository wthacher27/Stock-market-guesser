"""Tests run offline on the committed price snapshot, with all data in a throwaway folder.

This runs before any test module imports the app, so the settings below are in place when the app's
background refresher starts.
"""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="stock-guesser-test-")
atexit.register(shutil.rmtree, os.environ["DATA_DIR"], ignore_errors=True)

import market  # noqa: E402
import ml  # noqa: E402


def _offline(start):
    raise ConnectionError("tests run offline")


market._download = _offline  # load_history falls back to sp500.csv
ml.TEST_DAYS = 40            # a two-month backtest takes seconds, not minutes
