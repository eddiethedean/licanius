"""Row, report, ownership, and limit parity with streaming records normalization."""

import unittest
from dataclasses import replace
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

import licanius as lc
from licanius_csv_prototype import CsvDocumentError, CsvValidator
from workloads import (
    Order,
    comparable_report,
    compare_normalized_rows,
    encode,
    normalize_dictreader_file,
)


class NormalizeCsv(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "orders.csv"

    def compare(self, source, model=Order, *, options=None, coerce=True, **limits):
        self.path.write_bytes(source)
        options = options or lc.ValidationOptions(summarize=True)
        native = CsvValidator(model, options=options, coerce=coerce)
        report, rows = native.normalize_file(self.path, chunk_bytes=3, **limits)
        expected, expected_rows = normalize_dictreader_file(
            self.path, model, coerce=coerce, options=options, **limits
        )
        self.assertIs(type(report), type(expected))
        self.assertIs(report.operation, lc.ValidationOperation.NORMALIZE)
        self.assertEqual(comparable_report(report), comparable_report(expected))
        self.assertEqual(self.path.read_bytes(), source)
        return report, rows, compare_normalized_rows(rows, expected_rows)

    def test_reordered_header_quotes_numeric_types_and_nulls(self):
        data = (
            b"quantity,order_id,price,paid,memo,comment\r\n"
            b'2,18446744073709551615,-0,TrUe,"a,""quoted""\r\n'
            + '東京",NULL\r\n'.encode()
            + b"3,2,0.125,0,plain\r\n"
            + b"4,3,1e-9999,1,,"
        )
        report, rows, _ = self.compare(data)
        self.assertTrue(report.valid)
        self.assertEqual(report.rows_examined, 3)
        self.assertEqual(list(rows[0]), list(Order.compile().fields))
        self.assertEqual(rows[0]["memo"], 'a,"quoted"\r\n東京')
        self.assertEqual(rows[0]["order_id"], 18446744073709551615)
        self.assertEqual(rows[0]["price"].hex(), "-0x0.0p+0")
        self.assertIs(rows[0]["paid"], True)
        self.assertEqual([row["comment"] for row in rows], ["NULL", None, ""])

    def test_rows_own_their_text_after_source_closes(self):
        data = b'order_id,quantity,price,paid,memo,comment\n1,1,0,true,"two\nlines",\n2,2,0,false,"two\nlines",\n'
        report, rows, _ = self.compare(data)
        self.assertTrue(report.valid)
        self.path.unlink()
        self.assertIsNot(rows[0], rows[1])
        rows[0]["memo"] = "changed"
        self.assertEqual(rows[1]["memo"], "two\nlines")
        _, reread, _ = self.compare(data)
        self.assertEqual(reread[0]["memo"], "two\nlines")

    def test_strict_text_empty_input_and_scalar_type_mismatch(self):
        class Text(lc.ValidationModel):
            x: str
            y: str | None

        data = encode([("x", "y"), ("é", ""), ("line\nnext",)])
        report, rows, _ = self.compare(data, Text, coerce=False)
        self.assertTrue(report.valid)
        self.assertEqual(rows, [{"x": "é", "y": ""}, {"x": "line\nnext", "y": None}])
        for data in (b"", b"x,y\r\n\r\n"):
            report, rows, cost = self.compare(data, Text, coerce=False)
            self.assertTrue(report.valid)
            self.assertEqual(rows, [])
            self.assertEqual(cost, 64)
        report, rows, _ = self.compare(
            b"order_id,quantity,price,paid,memo,comment\n1,2,1,true,x,",
            coerce=False,
        )
        self.assertEqual(report.error_count, 4)
        self.assertIsNone(rows)
        self.assertTrue(
            all(issue.code.value == "type_mismatch" for issue in report.errors)
        )

    def test_late_failure_drops_rows_and_keeps_counting(self):
        data = (
            b"order_id,quantity,price,paid,memo,comment\n"
            b"1,2,1,true,x,\n"
            b"2,3,2,true,x,\n"
            b"3,0,3,false,x,\n"
            b"4,5,3,true,x,\n"
            b"5,6,-1,false,x,,extra"
        )
        prefix = b"\n".join(data.splitlines()[:3])
        _, _, budget = self.compare(prefix)
        for cap in (0, 1, 100):
            options = lc.ValidationOptions(max_errors=cap, summarize=True)
            report, rows, _ = self.compare(
                data, options=options, max_output_bytes=budget
            )
            self.assertIsNone(rows)
            self.assertEqual(report.rows_examined, 5)
            self.assertEqual(report.error_count, 3)
            self.assertEqual(len(report.errors), min(cap, 3))
        self.path.write_bytes(prefix + b'\n3,4,5,true,"unfinished')
        with self.assertRaises(CsvDocumentError):
            CsvValidator(Order, coerce=True).normalize_file(self.path, chunk_bytes=2)

    def test_exact_output_and_row_limits_match_baseline(self):
        data = encode(
            [
                Order.compile().fields,
                (1, 2, "0.125", "false", "é", ""),
                (2, 3, "-0", 1, "a", ""),
            ]
        )
        _, _, required = self.compare(data)
        report, rows, _ = self.compare(data, max_output_bytes=required, max_rows=2)
        self.assertTrue(report.valid)
        self.assertEqual(len(rows), 2)
        validator = CsvValidator(Order, coerce=True)
        options = lc.ValidationOptions()
        reference = partial(
            normalize_dictreader_file, model=Order, coerce=True, options=options
        )
        for kwargs, name, value in (
            ({"max_output_bytes": required - 1}, "max_output_bytes", required - 1),
            ({"max_output_bytes": 63}, "max_output_bytes", 63),
            ({"max_rows": 1}, "max_rows", 1),
            ({"max_rows": 0}, "max_rows", 0),
        ):
            for normalize in (validator.normalize_file, reference):
                with self.assertRaises(lc.LimitExceededError) as raised:
                    normalize(self.path, **kwargs)
                self.assertEqual(
                    (raised.exception.limit_name, raised.exception.limit), (name, value)
                )
        for kwargs in (
            {"max_rows": True},
            {"max_output_bytes": -1},
            {"chunk_bytes": 0},
        ):
            with self.assertRaises(lc.InvalidOptionError):
                validator.normalize_file(self.path, **kwargs)

    def test_normalization_workspace_preflight(self):
        data = encode([Order.compile().fields, (1, 2, 3, "true", "x", "")])
        report, _, _ = self.compare(data)
        needed = report.workspace.managed_bytes
        exact = lc.ValidationOptions(summarize=True, max_workspace_bytes=needed)
        exact_report, _, _ = self.compare(data, options=exact)
        self.assertEqual(
            exact_report.workspace, replace(report.workspace, limit_bytes=needed)
        )
        self.path.unlink()
        short = replace(exact, max_workspace_bytes=needed - 1)
        with self.assertRaises(lc.MemoryBudgetError) as raised:
            CsvValidator(Order, coerce=True, options=short).normalize_file(
                self.path, chunk_bytes=3
            )
        self.assertEqual(raised.exception.required_bytes, needed)


if __name__ == "__main__":
    unittest.main()
