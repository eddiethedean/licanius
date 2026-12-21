"""Read original accepted CSV records through the binary filter and pandas."""

import io
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import licanius as lc
from licanius_csv_prototype import CsvDocumentError, CsvValidator
from workloads import Order, comparable_report

try:
    import pandas as pd
except ImportError:
    pd = None


HEADER = b"order_id,quantity,price,paid,memo,comment\r\n"
FIRST = '1,2,3.0,true,"東京, ""yes""\r\nnext",\r\n'.encode()
LAST = b"6,4,1.25,false,last,"
DATA = (
    HEADER
    + FIRST
    + b'2,0,1,false,"rejected\r\nacross lines",\r\n'
    + b"3,2,1,unknown,text,\r\n"
    + b"\r\n"
    + b"4,2,1,true,x,,unexpected\r\n"
    + b"5,2\r\n"
    + LAST
)
ACCEPTED = HEADER + FIRST + LAST


class CsvFilterTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "orders.csv"
        self.path.write_bytes(DATA)
        self.options = lc.ValidationOptions(max_errors=2, summarize=True)
        self.validator = CsvValidator(Order, coerce=True, options=self.options)

    def test_byte_exact_forwarding_for_small_reads(self):
        expected = self.validator.validate_file(self.path)
        for chunk_bytes in (1, 3, 7, 64, 65536):
            with self.subTest(chunk_bytes=chunk_bytes):
                with self.validator.open_valid_csv(
                    self.path, chunk_bytes=chunk_bytes
                ) as stream:
                    self.assertIsNone(stream.report)
                    self.assertIsNone(stream.rows_skipped)
                    self.assertEqual(stream.read(0), b"")
                    self.assertTrue(stream.readable())
                    self.assertFalse(stream.seekable())
                    with self.assertRaises(TypeError):
                        stream.readinto(b"readonly")
                    output = b"".join(iter(lambda: stream.read(5), b""))
                    self.assertEqual(output, ACCEPTED)
                    self.assertEqual(stream.read(1), b"")
                self.assertTrue(stream.closed)
                self.assertEqual(stream.rows_skipped, 4)
                self.assertEqual(
                    comparable_report(stream.report), comparable_report(expected)
                )
                with self.assertRaises(ValueError):
                    stream.read(1)

    def test_all_rejected_and_early_close(self):
        self.path.write_bytes(HEADER + b"1,0,0,true,rejected,\r\n")
        with self.validator.open_valid_csv(self.path, chunk_bytes=3) as stream:
            self.assertEqual(stream.read(1), HEADER[:1])
        self.assertIsNone(stream.report)
        self.assertIsNone(stream.rows_skipped)
        with self.validator.open_valid_csv(self.path) as stream:
            self.assertEqual(stream.read(), HEADER)
            self.assertEqual(stream.rows_skipped, 1)
            self.assertEqual(stream.report.rows_examined, 1)

    def test_document_error_raises_and_closes_stream(self):
        self.path.write_bytes(HEADER + FIRST + b'4,3,1,true,"unfinished')
        with self.validator.open_valid_csv(self.path, chunk_bytes=4) as stream:
            self.assertEqual(stream.read(4), HEADER[:4])
            with self.assertRaises(CsvDocumentError):
                stream.read()
            self.assertTrue(stream.closed)
            self.assertIsNone(stream.report)
        self.path.write_bytes(HEADER + b"4,3,1,true," + b"x" * 70 + b",\r\n")
        validator = CsvValidator(Order, coerce=True, max_record_bytes=64)
        with validator.open_valid_csv(self.path, chunk_bytes=4) as stream:
            with self.assertRaises(lc.LimitExceededError):
                stream.read()
            self.assertIsNone(stream.report)

    def test_workspace_budget_includes_filter_buffer(self):
        with self.validator.open_valid_csv(self.path, chunk_bytes=17) as stream:
            while stream.read(17):
                pass
        needed = stream.report.workspace.managed_bytes
        exact = replace(self.options, max_workspace_bytes=needed)
        with CsvValidator(Order, coerce=True, options=exact).open_valid_csv(
            self.path, chunk_bytes=17
        ) as stream:
            self.assertEqual(stream.read(), ACCEPTED)
            self.assertEqual(stream.report.workspace.managed_bytes, needed)
        short = replace(exact, max_workspace_bytes=needed - 1)
        with self.assertRaises(lc.MemoryBudgetError) as raised:
            CsvValidator(Order, coerce=True, options=short).open_valid_csv(
                self.path.with_name("missing.csv"), chunk_bytes=17
            )
        self.assertEqual(raised.exception.required_bytes, needed)

    @unittest.skipIf(pd is None, "install pandas to exercise DataFrame ingestion")
    def test_pandas_full_and_chunked_reads_match_golden_csv(self):
        expected = pd.read_csv(io.BytesIO(ACCEPTED))
        with self.validator.open_valid_csv(self.path, chunk_bytes=3) as stream:
            actual = pd.read_csv(stream)
            self.assertEqual(stream.rows_skipped, 4)
        pd.testing.assert_frame_equal(actual, expected)
        self.assertEqual(actual["order_id"].tolist(), [1, 6])
        with self.validator.open_valid_csv(self.path, chunk_bytes=5) as stream:
            with pd.read_csv(stream, chunksize=1) as reader:
                chunks = list(reader)
            self.assertEqual(stream.report.rows_examined, 6)
        pd.testing.assert_frame_equal(pd.concat(chunks, ignore_index=True), expected)
        self.path.write_bytes(HEADER + b"1,0,1,true,rejected,\r\n")
        with self.validator.open_valid_csv(self.path) as stream:
            empty = pd.read_csv(stream)
            self.assertEqual(stream.rows_skipped, 1)
        self.assertTrue(empty.empty)
        self.assertEqual(list(empty.columns), list(Order.compile().fields))


if __name__ == "__main__":
    unittest.main()
