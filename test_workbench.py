"""Forward discovery from the distribution root to the real, unpacked test suite."""
from pathlib import Path
import unittest


def load_tests(loader, tests, pattern):
    source = Path(__file__).resolve().parent / "Pharking"
    if not (source / "harness" / "test_harness.py").is_file():
        raise RuntimeError("Missing Pharking sources. Extract the entire workbench archive.")
    suite = unittest.TestLoader().discover(
        str(source), pattern=pattern or "test*.py", top_level_dir=str(source)
    )
    if suite.countTestCases() == 0:
        raise RuntimeError("No workbench tests were discovered.")
    return suite
