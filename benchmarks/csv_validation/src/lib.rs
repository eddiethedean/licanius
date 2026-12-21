#![deny(unsafe_code)]

mod filter;
mod output;
mod parser;
mod source;

use std::{mem::size_of, path::PathBuf};

use filter::CsvFilter;
use licanius_engine::{
    BoundedText, ErrorCode, FailureCounts, PatternScratch, ScalarType, checked_count_add,
    scalar_conversion::parse_text_value, schema::CompiledField, workspace::check_budget,
};
use licanius_pyo3::{
    checker::prepare_host_schema,
    declarations::NativeFieldDeclaration,
    host::HostSchema,
    report::render_summary_entries,
    wire::{ReportCapacities, ValidationLayout, ValidationWire},
};
use output::{Limits, Output, Value};
use parser::{Cell, Records};
use pyo3::{
    create_exception,
    exceptions::{PyMemoryError, PyOverflowError, PyValueError},
    prelude::*,
    types::{PyBytes, PyList, PyString, PyTuple},
};
use source::{FileWindow, Input};

create_exception!(licanius_csv_prototype, CsvDocumentError, PyValueError);
create_exception!(licanius_csv_prototype, RecordLimit, PyValueError);
create_exception!(licanius_csv_prototype, WorkspaceLimit, PyMemoryError);
create_exception!(licanius_csv_prototype, OutputLimit, PyValueError);
create_exception!(licanius_csv_prototype, RowLimit, PyValueError);

const LAYOUT: ValidationLayout = ValidationLayout {
    field_capacity: "csv_record_buffers",
    row_capacities: false,
};

struct Issue {
    row: u64,
    field: Option<usize>,
    code: ErrorCode,
}

struct Report {
    rows: u64,
    findings: u64,
    samples: Vec<Issue>,
    summary: Option<FailureCounts>,
}

struct Request {
    coerce: bool,
    cap: usize,
    summarize: bool,
    max_record_bytes: usize,
    budget: usize,
    field_limit: isize,
}

type ScanResult = (Py<PyTuple>, Option<Py<PyList>>);

impl Report {
    fn add(&mut self, field: Option<usize>, code: ErrorCode, cap: usize) -> PyResult<()> {
        self.findings = increment(self.findings)?;
        if self.samples.len() < cap {
            self.samples.push(Issue {
                row: self.rows,
                field,
                code,
            });
        }
        if let Some(summary) = &mut self.summary {
            summary.add(field, code, 1).map_err(engine_error)?;
        }
        Ok(())
    }
}

#[pyclass(module = "licanius_csv_prototype._native", frozen)]
struct Plan {
    schema: HostSchema,
    keys: Vec<Py<PyString>>,
}

#[pymethods]
impl Plan {
    #[new]
    fn new(
        py: Python<'_>,
        fields: Vec<NativeFieldDeclaration>,
        rules: Option<&Bound<'_, PyList>>,
    ) -> PyResult<Self> {
        let (schema, keys) = prepare_host_schema(py, fields, None, rules, None, None, None, None)?;
        if schema.fields().is_empty()
            || schema
                .fields()
                .iter()
                .any(|field| !supported(field.primitive))
        {
            return Err(PyValueError::new_err(
                "expected nonempty text, numeric, or boolean fields",
            ));
        }
        Ok(Self { schema, keys })
    }

    fn required_bytes(
        &self,
        max_record_bytes: usize,
        cap: usize,
        summarize: bool,
    ) -> PyResult<usize> {
        if max_record_bytes == 0 {
            return Err(PyValueError::new_err("max_record_bytes must be positive"));
        }
        let width = self.schema.fields().len();
        sum_bytes(&[
            Scanner::required_bytes(width, max_record_bytes, cap, summarize)?,
            PatternScratch::required_bytes(self.schema.max_pattern_states())
                .ok_or_else(workspace_overflow)?,
        ])
    }

    #[allow(clippy::too_many_arguments)]
    fn validate(
        &self,
        source: &Bound<'_, PyBytes>,
        coerce: bool,
        cap: usize,
        summarize: bool,
        max_record_bytes: usize,
        budget: usize,
        field_limit: isize,
    ) -> PyResult<Py<PyTuple>> {
        let required = self.required_bytes(max_record_bytes, cap, summarize)?;
        require_budget(required, budget)?;
        self.scan(
            source.py(),
            Input::Bytes(source.as_bytes()),
            Request {
                coerce,
                cap,
                summarize,
                max_record_bytes,
                budget,
                field_limit,
            },
            None,
        )
        .map(|(wire, _)| wire)
    }

    #[allow(clippy::too_many_arguments)]
    fn validate_file(
        &self,
        py: Python<'_>,
        path: PathBuf,
        coerce: bool,
        cap: usize,
        summarize: bool,
        max_record_bytes: usize,
        budget: usize,
        field_limit: isize,
        chunk_bytes: usize,
    ) -> PyResult<Py<PyTuple>> {
        self.scan_file(
            py,
            path,
            chunk_bytes,
            Request {
                coerce,
                cap,
                summarize,
                max_record_bytes,
                budget,
                field_limit,
            },
            None,
        )
        .map(|(wire, _)| wire)
    }

    #[allow(clippy::too_many_arguments)]
    fn open_valid_csv(
        slf: Py<Self>,
        py: Python<'_>,
        path: PathBuf,
        coerce: bool,
        cap: usize,
        summarize: bool,
        max_record_bytes: usize,
        budget: usize,
        field_limit: isize,
        chunk_bytes: usize,
    ) -> PyResult<CsvFilter> {
        CsvFilter::open(
            py,
            slf,
            path,
            chunk_bytes,
            Request {
                coerce,
                cap,
                summarize,
                max_record_bytes,
                budget,
                field_limit,
            },
        )
    }

    #[allow(clippy::too_many_arguments)]
    fn normalize_file(
        &self,
        py: Python<'_>,
        path: PathBuf,
        coerce: bool,
        cap: usize,
        summarize: bool,
        max_record_bytes: usize,
        budget: usize,
        field_limit: isize,
        chunk_bytes: usize,
        limits: Limits,
    ) -> PyResult<ScanResult> {
        self.scan_file(
            py,
            path,
            chunk_bytes,
            Request {
                coerce,
                cap,
                summarize,
                max_record_bytes,
                budget,
                field_limit,
            },
            Some(limits),
        )
    }
}

impl Plan {
    fn scan_file(
        &self,
        py: Python<'_>,
        path: PathBuf,
        chunk_bytes: usize,
        request: Request,
        limits: Option<Limits>,
    ) -> PyResult<ScanResult> {
        let required = sum_bytes(&[
            self.required_bytes(request.max_record_bytes, request.cap, request.summarize)?,
            FileWindow::required_bytes(request.max_record_bytes, chunk_bytes)?,
            if limits.is_some() {
                Output::required_bytes(self.keys.len())?
            } else {
                0
            },
        ])?;
        require_budget(required, request.budget)?;
        if let Some(limits) = limits {
            limits.check_minimum()?;
        }
        let file = FileWindow::open(py, path, request.max_record_bytes, chunk_bytes)?;
        self.scan(py, Input::File(file), request, limits)
    }

    fn scan(
        &self,
        py: Python<'_>,
        mut source: Input<'_>,
        request: Request,
        limits: Option<Limits>,
    ) -> PyResult<ScanResult> {
        let mut output = limits
            .map(|limits| Output::new(py, self.keys.len(), limits))
            .transpose()?;
        let extra_workspace = output.as_ref().map_or(Ok(0), Output::managed_bytes)?;
        let mut scan = Scanner::new(
            self.keys.len(),
            &self.schema,
            request,
            source.capacity_bytes(),
            extra_workspace,
        )?;
        while let Some(record) = scan.next(py, self, source.window(py)?, limits, &mut output)? {
            source.advance(record.bytes);
        }
        Ok((scan.pack(py, &self.schema)?, output.map(Output::finish)))
    }
}

#[derive(PartialEq, Eq)]
enum RecordKind {
    Header,
    Valid,
    Invalid,
    Blank,
}

struct ScannedRecord {
    bytes: usize,
    kind: RecordKind,
}

struct Scanner {
    request: Request,
    records: Records,
    positions: Vec<usize>,
    regex: PatternScratch,
    report: Report,
    capacities: ReportCapacities,
    managed: usize,
    offset: u64,
    records_read: u64,
}

impl Scanner {
    fn required_bytes(
        width: usize,
        max_record_bytes: usize,
        cap: usize,
        summarize: bool,
    ) -> PyResult<usize> {
        let summary_bytes = if summarize {
            FailureCounts::required_bytes(width, true).map_err(engine_error)?
        } else {
            0
        };
        sum_bytes(&[
            size_of::<Input<'_>>(),
            size_of::<Self>(),
            max_record_bytes,
            bytes_for::<Cell>(width)?,
            bytes_for::<usize>(width)?,
            bytes_for::<Issue>(cap)?,
            summary_bytes,
        ])
    }

    fn new(
        width: usize,
        schema: &HostSchema,
        request: Request,
        input_workspace: usize,
        extra_workspace: usize,
    ) -> PyResult<Self> {
        let records = Records::new(width, request.max_record_bytes, request.field_limit)?;
        let mut positions = reserve(width)?;
        positions.resize(width, usize::MAX);
        let regex = PatternScratch::try_new(schema.max_pattern_states()).map_err(engine_error)?;
        let report = Report {
            rows: 0,
            findings: 0,
            samples: reserve(request.cap)?,
            summary: request
                .summarize
                .then(|| FailureCounts::try_new(width, true))
                .transpose()
                .map_err(engine_error)?,
        };
        let capacities = ReportCapacities {
            report: size_of::<Input<'_>>() + size_of::<Self>(),
            fields: sum_bytes(&[
                input_workspace,
                records.capacity_bytes(),
                bytes_for::<usize>(positions.capacity())?,
                extra_workspace,
            ])?,
            samples: report.samples.capacity() * size_of::<Issue>(),
            summary: report.summary.as_ref().map_or(0, FailureCounts::bytes),
            text: regex.bytes(),
            ..Default::default()
        };
        let managed = sum_bytes(&[
            capacities.report,
            capacities.fields,
            capacities.samples,
            capacities.summary,
            capacities.text,
        ])?;
        require_budget(managed, request.budget)?;
        Ok(Self {
            request,
            records,
            positions,
            regex,
            report,
            capacities,
            managed,
            offset: 0,
            records_read: 0,
        })
    }

    fn next(
        &mut self,
        py: Python<'_>,
        plan: &Plan,
        window: &[u8],
        limits: Option<Limits>,
        output: &mut Option<Output<'_>>,
    ) -> PyResult<Option<ScannedRecord>> {
        if checked_count_add(self.offset, window.len() as u64).is_none() {
            return Err(PyOverflowError::new_err("CSV source byte offset overflow"));
        }
        let Some(consumed) = self.records.next(window, self.offset)? else {
            return Ok(None);
        };
        let kind = if self.records_read == 0 {
            bind_header(&plan.schema, &self.records, window, &mut self.positions)?;
            RecordKind::Header
        } else if self.records.cells.is_empty() {
            RecordKind::Blank
        } else {
            if let Some(limits) = limits {
                limits.check_row(self.report.rows)?;
            }
            let previous_findings = self.report.findings;
            for (index, (field, &column)) in plan
                .schema
                .compiled_fields()
                .zip(&self.positions)
                .enumerate()
            {
                let text = self
                    .records
                    .cells
                    .get(column)
                    .map(|cell| self.records.text(window, cell));
                match check_cell(field, text, self.request.coerce, &mut self.regex)? {
                    Ok(value) => {
                        if let Some(output) = output {
                            output.values.push(value);
                        }
                    }
                    Err(code) => {
                        *output = None;
                        self.report.add(Some(index), code, self.request.cap)?;
                    }
                }
            }
            if self.records.extra {
                // DictReader groups excess cells under a single None key.
                *output = None;
                self.report
                    .add(None, ErrorCode::InvalidKey, self.request.cap)?;
            }
            if let Some(output) = output {
                output.emit(&self.records, window, &self.positions, &plan.keys)?;
            }
            self.report.rows = increment(self.report.rows)?;
            if self.report.findings == previous_findings {
                RecordKind::Valid
            } else {
                RecordKind::Invalid
            }
        };
        self.offset += consumed as u64;
        self.records_read += 1;
        if self.records_read.is_multiple_of(4096) {
            py.check_signals()?;
        }
        Ok(Some(ScannedRecord {
            bytes: consumed,
            kind,
        }))
    }

    fn pack(&self, py: Python<'_>, schema: &HostSchema) -> PyResult<Py<PyTuple>> {
        let issues = PyList::empty(py);
        for issue in &self.report.samples {
            let name = issue
                .field
                .map(|index| BoundedText::<256>::new(&schema.fields()[index].name));
            issues.append((
                issue.row,
                issue.field,
                name.as_ref().map(BoundedText::as_str),
                issue.code.as_str(),
            ))?;
        }
        let summary = self
            .report
            .summary
            .as_ref()
            .map(|counts| {
                render_summary_entries(py, counts.entries(), |index| {
                    Some(&schema.fields()[index].name)
                })
            })
            .transpose()?;
        ValidationWire {
            rows: self.report.rows,
            count: self.report.findings,
            managed: self.managed,
            requested: 1,
            effective: usize::from(self.report.rows != 0),
            capacities: self.capacities,
            layout: LAYOUT,
        }
        .pack(issues, &[], summary, Some(&schema.report_capacities))
    }
}

fn bind_header(
    schema: &HostSchema,
    records: &Records,
    window: &[u8],
    positions: &mut [usize],
) -> PyResult<()> {
    if records.extra || records.cells.len() != positions.len() {
        return Err(CsvDocumentError::new_err(("header_width", 0)));
    }
    for (column, cell) in records.cells.iter().enumerate() {
        let Some(index) = schema.field_index(records.text(window, cell)) else {
            return Err(CsvDocumentError::new_err(("unknown_header", 0)));
        };
        if positions[index] != usize::MAX {
            return Err(CsvDocumentError::new_err(("duplicate_header", 0)));
        }
        positions[index] = column;
    }
    Ok(())
}

fn supported(primitive: ScalarType) -> bool {
    use ScalarType::*;
    matches!(
        primitive,
        Utf8 | Bool
            | Float32
            | Float64
            | UInt8
            | UInt16
            | UInt32
            | UInt64
            | Int8
            | Int16
            | Int32
            | Int64
    )
}

fn check_cell(
    field: CompiledField<'_>,
    text: Option<&str>,
    coerce: bool,
    regex: &mut PatternScratch,
) -> PyResult<Result<Value, ErrorCode>> {
    let spec = field.spec();
    let Some(text) = text else {
        return Ok(if spec.nullable {
            Ok(Value::Null)
        } else {
            Err(ErrorCode::NullNotAllowed)
        });
    };
    if spec.primitive.is_text() {
        if let Some(rules) = field.scalar_rules()
            && let Some(code) = rules.check_text(text, regex).map_err(engine_error)?
        {
            return Ok(Err(code));
        }
        return Ok(Ok(Value::Text(text.len())));
    }
    if !coerce {
        return Ok(Err(ErrorCode::TypeMismatch));
    }
    Ok(parse_text_value(text, spec.primitive).and_then(|value| {
        field
            .check_scalar(value)
            .map_or(Ok(Value::Scalar(value)), Err)
    }))
}

fn increment(count: u64) -> PyResult<u64> {
    checked_count_add(count, 1)
        .ok_or_else(|| PyOverflowError::new_err("CSV validation count overflow"))
}

fn bytes_for<T>(capacity: usize) -> PyResult<usize> {
    capacity
        .checked_mul(size_of::<T>())
        .ok_or_else(workspace_overflow)
}

fn sum_bytes(parts: &[usize]) -> PyResult<usize> {
    parts.iter().try_fold(0usize, |bytes, &part| {
        bytes.checked_add(part).ok_or_else(workspace_overflow)
    })
}

fn require_budget(required: usize, budget: usize) -> PyResult<()> {
    check_budget(required, budget)
        .map_err(|error| WorkspaceLimit::new_err((error.required_bytes, error.budget_bytes)))
}

fn workspace_overflow() -> PyErr {
    PyOverflowError::new_err("CSV managed workspace size overflow")
}

fn engine_error(error: licanius_engine::EngineError) -> PyErr {
    use licanius_engine::EngineError;
    match error {
        EngineError::Reservation(_) => PyMemoryError::new_err(error.to_string()),
        EngineError::CountOverflow(_) | EngineError::WorkspaceOverflow => {
            PyOverflowError::new_err(error.to_string())
        }
        _ => PyValueError::new_err(error.to_string()),
    }
}

fn reserve<T>(capacity: usize) -> PyResult<Vec<T>> {
    let mut storage = Vec::new();
    storage
        .try_reserve_exact(capacity)
        .map_err(|_| PyMemoryError::new_err("could not reserve CSV managed workspace"))?;
    Ok(storage)
}

#[pymodule(gil_used = true)]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Plan>()?;
    module.add_class::<CsvFilter>()?;
    module.add(
        "CsvDocumentError",
        module.py().get_type::<CsvDocumentError>(),
    )?;
    module.add("RecordLimit", module.py().get_type::<RecordLimit>())?;
    module.add("WorkspaceLimit", module.py().get_type::<WorkspaceLimit>())?;
    module.add("OutputLimit", module.py().get_type::<OutputLimit>())?;
    module.add("RowLimit", module.py().get_type::<RowLimit>())?;
    Ok(())
}
