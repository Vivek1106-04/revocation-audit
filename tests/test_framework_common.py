import contextlib
import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "frameworks"))

from common import COLUMNS, canary, report  # noqa: E402


class ReportTest(unittest.TestCase):
    def test_prints_one_json_row_with_every_column(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            report("fw", "1.0", "store", notes="n", **{c: "no" for c in COLUMNS})
        row = json.loads(out.getvalue())
        self.assertEqual(row["framework"], "fw")
        self.assertTrue(all(row[c] == "no" for c in COLUMNS))

    def test_missing_column_raises(self):
        with self.assertRaises(ValueError):
            report("fw", "1.0", "store", scoped="yes")

    def test_canary_is_unique(self):
        self.assertNotEqual(canary("x"), canary("x"))
        self.assertTrue(canary("x").startswith("CANARY-fw-x-"))


if __name__ == "__main__":
    unittest.main()
