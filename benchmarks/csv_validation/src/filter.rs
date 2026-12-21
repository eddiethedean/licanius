//! Forward original CSV records from a resumable, bounded validation scan.
use std::path::PathBuf;

use pyo3::{
    exceptions::PyValueError,
    prelude::*,
    types::{PyBytes, PyTuple},
};

use crate::{
    Plan, RecordKind, Request, Scanner, increment, require_budget, reserve,
    source::{FileWindow, Input},
    sum_bytes,
};

#[pyclass(module = "licanius_csv_prototype._native")]
pub(super) struct CsvFilter {
    plan: Py<Plan>,
    state: Option<FilterState>,
    completed: Option<(Py<PyTuple>, u64)>,
}

struct FilterState {
    input: Input<'static>,
    scanner: Scanner,
    buffer: Vec<u8>,
    pending: usize,
    rejected: u64,
}

impl CsvFilter {
    pub(super) fn open(
        py: Python<'_>,
        plan: Py<Plan>,
        path: PathBuf,
        chunk_bytes: usize,
        request: Request,
    ) -> PyResult<Self> {
        let native = plan.get();
        let state_header = size_of::<FilterState>() - size_of::<Scanner>() - size_of::<Input<'_>>();
        let required = sum_bytes(&[
            native.required_bytes(request.max_record_bytes, request.cap, request.summarize)?,
            FileWindow::required_bytes(request.max_record_bytes, chunk_bytes)?,
            state_header,
            chunk_bytes,
        ])?;
        require_budget(required, request.budget)?;
        let buffer = reserve(chunk_bytes)?;
        let input = Input::File(FileWindow::open(
            py,
            path,
            request.max_record_bytes,
            chunk_bytes,
        )?);
        let scanner = Scanner::new(
            native.keys.len(),
            &native.schema,
            request,
            input.capacity_bytes(),
            sum_bytes(&[state_header, buffer.capacity()])?,
        )?;
        Ok(Self {
            plan,
            state: Some(FilterState {
                input,
                scanner,
                buffer,
                pending: 0,
                rejected: 0,
            }),
            completed: None,
        })
    }
}

#[pymethods]
impl CsvFilter {
    fn read<'py>(&mut self, py: Python<'py>, size: usize) -> PyResult<Bound<'py, PyBytes>> {
        if self.completed.is_some() || size == 0 {
            return Ok(PyBytes::new(py, b""));
        }
        let state = self
            .state
            .as_mut()
            .ok_or_else(|| PyValueError::new_err("filtered CSV scan is closed"))?;
        match state.read(py, self.plan.get(), size) {
            Ok((bytes, completed)) => {
                if let Some(report) = completed {
                    self.completed = Some(report);
                    self.state = None;
                }
                Ok(bytes)
            }
            Err(error) => {
                self.state = None;
                Err(error)
            }
        }
    }

    fn close(&mut self) {
        self.state = None;
    }

    #[getter]
    fn completed(&self, py: Python<'_>) -> Option<(Py<PyTuple>, u64)> {
        self.completed
            .as_ref()
            .map(|(report, rejected)| (report.clone_ref(py), *rejected))
    }
}

type FilterRead<'py> = (Bound<'py, PyBytes>, Option<(Py<PyTuple>, u64)>);

impl FilterState {
    fn read<'py>(
        &mut self,
        py: Python<'py>,
        plan: &Plan,
        size: usize,
    ) -> PyResult<FilterRead<'py>> {
        self.buffer.clear();
        let limit = size.min(self.buffer.capacity());
        while self.buffer.len() < limit {
            let window = self.input.window(py)?;
            if self.pending == 0 {
                let Some(record) = self.scanner.next(py, plan, window, None, &mut None)? else {
                    let report = self.scanner.pack(py, &plan.schema)?;
                    return Ok((
                        PyBytes::new(py, &self.buffer),
                        Some((report, self.rejected)),
                    ));
                };
                match record.kind {
                    RecordKind::Header | RecordKind::Valid => self.pending = record.bytes,
                    RecordKind::Invalid | RecordKind::Blank => {
                        if record.kind == RecordKind::Invalid {
                            self.rejected = increment(self.rejected)?;
                        }
                        self.input.advance(record.bytes);
                        continue;
                    }
                }
            }
            let count = self.pending.min(limit - self.buffer.len());
            self.buffer.extend_from_slice(&window[..count]);
            self.input.advance(count);
            self.pending -= count;
        }
        Ok((PyBytes::new(py, &self.buffer), None))
    }
}
