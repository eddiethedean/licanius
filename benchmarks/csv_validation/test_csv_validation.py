"""Parity tests against installed csv.DictReader plus Licanius records."""

import csv
import random
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

import licanius as lc
from licanius_csv_prototype import CsvDocumentError, CsvValidator
from workloads import (
    Order,
    comparable_report,
    encode,
    validate_dictreader,
    validate_dictreader_file,
)


class CsvParity(unittest.TestCase):
    def compare(self, data, model=Order, *, coerce=True, options=None):
        options = options or lc.ValidationOptions(summarize=True)
        prototype = CsvValidator(model, coerce=coerce, options=options)
        actual = prototype.validate(data)
        expected = validate_dictreader(data, model, coerce=coerce, options=options)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "orders.csv"
            path.write_bytes(data)
            streamed = prototype.validate_file(path)
            from_file = validate_dictreader_file(
                path, model, coerce=coerce, options=options
            )
        self.assertIs(type(actual), type(expected))
        self.assertEqual(comparable_report(actual), comparable_report(expected))
        self.assertEqual(comparable_report(streamed), comparable_report(from_file))
        self.assertEqual(comparable_report(streamed), comparable_report(actual))
        self.assertEqual(
            actual.workspace.managed_bytes,
            sum(size for _, size in actual.workspace.categories),
        )
        return actual

    def test_file_chunk_splits_preserve_report_and_workspace(self):
        data = (
            b"paid,quantity,order_id,price,memo,comment\r\n"
            + 'true,1,2,3.5,"東京, ""yes""\r\nnext",\r\n'.encode()
            + b"false,22,3,4.5,x\r\n\r\n"
            + b"true,,4,5.5,y,,extra\r"
            + b"true,1,5,-1,end,"
        )
        options = lc.ValidationOptions(max_errors=2, summarize=True)
        prototype = CsvValidator(
            Order, coerce=True, options=options, max_record_bytes=64
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "orders.csv"
            path.write_bytes(data)
            expected = validate_dictreader_file(
                path, Order, coerce=True, options=options
            )
            for chunk_bytes in range(1, len(data) + 1):
                with self.subTest(chunk_bytes=chunk_bytes):
                    actual = prototype.validate_file(path, chunk_bytes=chunk_bytes)
                    self.assertEqual(
                        comparable_report(actual), comparable_report(expected)
                    )
                    self.assertEqual(
                        actual.workspace.managed_bytes,
                        prototype.validate(data).workspace.managed_bytes
                        + 64
                        + chunk_bytes,
                    )

    def test_file_eof_limit_errors_and_reuse(self):
        class Memo(lc.ValidationModel):
            x: str

        prototype = CsvValidator(Memo, max_record_bytes=8)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "memo.csv"
            for terminator in (b"", b"\r", b"\n", b"\r\n"):
                data = b"x\r\n" + b"y" * (8 - len(terminator)) + terminator
                path.write_bytes(data)
                self.assertTrue(prototype.validate_file(path, chunk_bytes=1).valid)
            path.write_bytes(b"x\r\n" + b"1234567\r\n")
            with self.assertRaises(lc.LimitExceededError):
                prototype.validate_file(path, chunk_bytes=1)
            path.write_bytes(b'x\r\nvalid\r\n"bad')
            with self.assertRaises(CsvDocumentError) as raised:
                prototype.validate_file(path, chunk_bytes=2)
            self.assertEqual(raised.exception.args, ("unclosed_quote", 10))
            path.write_bytes(b"x\r\n\xff\r\n")
            with self.assertRaises(CsvDocumentError) as raised:
                prototype.validate_file(path, chunk_bytes=1)
            self.assertEqual(raised.exception.args, ("invalid_utf8", 3))
            path.write_bytes(b"x\r\ngood\r\n")
            self.assertTrue(prototype.validate_file(str(path), chunk_bytes=2).valid)

    def test_file_workspace_preflight_and_io_errors(self):
        options = lc.ValidationOptions(max_errors=0)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "orders.csv"
            path.write_bytes(b"order_id,quantity,price,paid,memo,comment\r\n")
            report = CsvValidator(Order, options=options).validate_file(
                path, chunk_bytes=17
            )
            needed = report.workspace.managed_bytes
            exact = replace(options, max_workspace_bytes=needed)
            self.assertEqual(
                CsvValidator(Order, options=exact)
                .validate_file(path, chunk_bytes=17)
                .workspace,
                replace(report.workspace, limit_bytes=needed),
            )
            missing = path.with_name("missing.csv")
            short = replace(exact, max_workspace_bytes=needed - 1)
            with self.assertRaises(lc.MemoryBudgetError) as raised:
                CsvValidator(Order, options=short).validate_file(
                    missing, chunk_bytes=17
                )
            self.assertEqual(raised.exception.required_bytes, needed)
            with self.assertRaises(FileNotFoundError):
                CsvValidator(Order, options=exact).validate_file(
                    missing, chunk_bytes=17
                )
            with self.assertRaises(lc.InvalidOptionError):
                CsvValidator(Order).validate_file(missing, chunk_bytes=0)

    def test_ordered_findings_prefix_and_examples(self):
        data = (
            b"paid,quantity,order_id,price,memo,comment\r\n"
            b'yes,0,0,1.2,"a,b","two\r\nlines"\r\n'
            b"\r\n"
            b"true,256,7,-1,x\r\n"
            b"false,4,9,1.0,x,,extra,more\r\n"
            b"true,4,10,1.0\r\n"
        )
        full = self.compare(
            data, options=lc.ValidationOptions(max_errors=100, summarize=True)
        )
        self.assertEqual(full.rows_examined, 4)
        self.assertEqual(full.error_count, 7)
        self.assertEqual(
            [(issue.row, issue.field, issue.code.value) for issue in full.errors],
            [
                (0, "order_id", "lower_bound"),
                (0, "quantity", "lower_bound"),
                (0, "paid", "invalid_token"),
                (1, "quantity", "out_of_range"),
                (1, "price", "lower_bound"),
                (2, None, "invalid_key"),
                (3, "memo", "null_not_allowed"),
            ],
        )
        for cap in (0, 1, 4, 7, 100):
            with self.subTest(cap=cap):
                report = self.compare(
                    data, options=lc.ValidationOptions(max_errors=cap, summarize=True)
                )
                self.assertEqual(report.errors, full.errors[:cap])
                self.assertEqual(report.failure_summary, full.failure_summary)

    def test_strict_is_default_and_empty_is_text(self):
        data = b"order_id,quantity,price,paid,memo,comment\n1,2,3.0,true,,"
        opted_in = self.compare(data)
        self.assertTrue(opted_in.valid)
        strict = self.compare(data, coerce=False)
        self.assertEqual(CsvValidator(Order).validate(data).errors, strict.errors)
        self.assertEqual(strict.error_count, 4)
        self.assertTrue(
            all(issue.code.value == "type_mismatch" for issue in strict.errors)
        )

    def test_quoted_unicode_and_rule_parity(self):
        class Document(lc.ValidationModel):
            name: Annotated[str, lc.MinLength(2), lc.MaxLength(5)]
            code: Annotated[str, lc.Pattern(r"[A-Z]+"), lc.MaxByteLength(8)]
            counter: Annotated[int, lc.MultipleOf(3)]

        rows = [
            ("counter", "code", "name"),
            ("3", "AB", "é😀"),
            ("8", "xx", '"'),
            ("+9", "x\r\ny", "北京,上海"),
            ("-6", "", "abcdef"),
        ]
        self.compare(encode(rows), Document)

    def test_seeded_ragged_quotes_and_text_coercion(self):
        rng = random.Random(85971)
        pool = (
            ["0", "1", "+8", "18446744073709551615", "18446744073709551616", "９"],
            ["", "-0", " +12\t", "20", "21", "255", "256", "0x10"],
            ["-0.0", "1e-323", "1e-9999", "1e9999", "NaN", "32.5", "-3", "1" * 129],
            ["false", "TrUe", "2", "0", " TRUE\n", "no"],
            ["", "x" * 36, "x" * 37, "é,東京", '"quoted"', "a\r\nb"],
            ["", "東京", "more\nlines", "embedded\x00value"],
        )
        rows = [Order.compile().fields]
        for _ in range(512):
            row = [rng.choice(items) for items in pool]
            width = rng.randrange(9)
            rows.append(row[:width] if width <= 6 else row + ["extra"] * (width - 6))
        data = encode(rows)
        for coerce in (False, True):
            self.compare(data, coerce=coerce)
            self.compare(
                data, coerce=coerce, options=lc.ValidationOptions(max_errors=0)
            )

    def test_header_only_empty_and_bare_cr(self):
        heading = b"order_id,quantity,price,paid,memo,comment"
        for data in (
            b"",
            heading,
            heading + b"\r\n\r\n",
            heading + b"\r1,2,0,true,x,\r",
        ):
            self.compare(data)

    def test_malformed_headers_encoding_and_quotes_fail_explicitly(self):
        heading = b"order_id,quantity,price,paid,memo,comment\n"
        documents = (
            (b"order_id,order_id,price,paid,memo,comment\n", "duplicate_header"),
            (b"order_id,quantity,price,paid,memo,other\n", "unknown_header"),
            (b"order_id,quantity\n", "header_width"),
            (heading + b'1,2,1,true,"unfinished', "unclosed_quote"),
            (heading + b'1,2,1,true,"good"x,\n', "invalid_record_terminator"),
            (heading + b"1,2,1,true,\xff,\n", "invalid_utf8"),
            (heading + b"1,2,1,true,memo,,\xff\n", "invalid_utf8"),
        )
        prepared = CsvValidator(Order, coerce=True)
        for document, code in documents:
            with self.subTest(code=code), self.assertRaises(CsvDocumentError) as raised:
                prepared.validate(document)
            self.assertEqual(raised.exception.args[0], code)
        self.assertTrue(prepared.validate(heading + b"1,2,1,true,memo,").valid)

    def test_exact_reservation_and_record_limit(self):
        class Memo(lc.ValidationModel):
            x: str

        data = b'x\r\n"a""b"\r\n'
        options = lc.ValidationOptions(max_errors=1, summarize=True)
        report = CsvValidator(Memo, options=options, max_record_bytes=8).validate(data)
        self.assertTrue(report.valid)
        needed = report.workspace.managed_bytes
        exact = replace(options, max_workspace_bytes=needed)
        self.assertEqual(
            CsvValidator(Memo, options=exact, max_record_bytes=8)
            .validate(data)
            .workspace,
            replace(report.workspace, limit_bytes=needed),
        )
        with self.assertRaises(lc.MemoryBudgetError) as raised:
            CsvValidator(
                Memo,
                options=replace(exact, max_workspace_bytes=needed - 1),
                max_record_bytes=8,
            )
        self.assertEqual(raised.exception.required_bytes, needed)
        with self.assertRaises(lc.LimitExceededError):
            CsvValidator(Memo, max_record_bytes=7).validate(data)
        # UTF-8 split at a limit is still a record limit, not a decode finding.
        with self.assertRaises(lc.LimitExceededError):
            CsvValidator(Memo, max_record_bytes=2).validate("x\n東".encode())

    def test_field_limit_counts_unicode_characters(self):
        class X(lc.ValidationModel):
            x: str

        data = "x\né日\n".encode()
        limit = csv.field_size_limit(2)
        try:
            self.compare(data, X)
            csv.field_size_limit(1)
            with self.assertRaisesRegex(CsvDocumentError, "field_size_limit"):
                CsvValidator(X).validate(data)
        finally:
            csv.field_size_limit(limit)

    def test_rejects_unsupported_source_and_schema(self):
        class Outer(lc.ValidationModel):
            order: Order

        with self.assertRaises(lc.UnsupportedInputError):
            CsvValidator(Outer)
        with self.assertRaises(lc.UnsupportedInputError):
            CsvValidator(Order).validate(bytearray(b""))
        with self.assertRaises(lc.InvalidOptionError):
            CsvValidator(Order, coerce=1)


if __name__ == "__main__":
    unittest.main()
