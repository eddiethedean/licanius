//! Glue for ordered scans on the existing Arrow import routes.

use std::iter::Peekable;
use std::slice::Iter;

use arrow_array::RecordBatch;
use licanius_core::dataset::{Plan, Sample, Workspace};
use licanius_core::{CompiledSchema, CoreError};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};

use crate::errors::{invalid_option, map_core_error, memory_budget_error};

use super::ArrowRequest;

pub(crate) struct DatasetScan<'a> {
    plan: &'a Plan,
    workspace: Workspace,
}

impl<'a> DatasetScan<'a> {
    pub(super) fn reserve(
        py: Python<'_>,
        schema: &'a CompiledSchema,
        root_fields: usize,
        base: usize,
        request: &ArrowRequest,
    ) -> PyResult<Option<Self>> {
        let Some(plan) = schema.dataset() else {
            return Ok(None);
        };
        let cap = request.metadata.max_errors;
        let budget = request.metadata.memory_budget;
        let capacity = plan
            .capacity(root_fields, cap, request.summarize)
            .map_err(invalid_option)?;
        let required = base
            .checked_add(capacity.total)
            .ok_or_else(|| invalid_option(CoreError::WorkspaceOverflow))?;
        if required > budget {
            return Err(memory_budget_error(py, required, budget));
        }
        let workspace = Workspace::new(plan, root_fields, cap, request.summarize)
            .map_err(|error| map_core_error(py, error, budget))?;
        let state = Self { plan, workspace };
        Self::combined_capacity(py, Some(&state), base, budget)?;
        Ok(Some(state))
    }

    pub(super) fn combined_capacity(
        py: Python<'_>,
        state: Option<&Self>,
        base: usize,
        budget: usize,
    ) -> PyResult<usize> {
        let required = base
            .checked_add(state.map_or(0, Self::bytes))
            .ok_or_else(|| invalid_option(CoreError::WorkspaceOverflow))?;
        if required > budget {
            return Err(memory_budget_error(py, required, budget));
        }
        Ok(required)
    }

    pub(super) fn bytes(&self) -> usize {
        self.workspace.capacity.total
    }

    pub(super) fn scan(
        &mut self,
        py: Python<'_>,
        batch: &RecordBatch,
        schema: &CompiledSchema,
        budget: usize,
    ) -> PyResult<()> {
        let mut signal = None;
        let complete = py
            .detach(|| {
                self.workspace.scan(self.plan, schema, batch, &mut || {
                    crate::check_scan_signals(&mut signal)
                })
            })
            .map_err(|error| map_core_error(py, error, budget))?;
        if complete {
            py.check_signals()
        } else {
            Err(crate::scan_signal_error(signal))
        }
    }

    pub(super) fn finish(mut self, py: Python<'_>, budget: usize) -> PyResult<Self> {
        self.workspace
            .finish(self.plan)
            .map_err(|error| map_core_error(py, error, budget))?;
        Ok(self)
    }

    pub(crate) fn summary(&self) -> Option<&licanius_core::dataset::Summary> {
        self.workspace.counts.as_ref()
    }

    pub(crate) fn report_totals(
        &self,
        ordinary_errors: u64,
        ordinary_samples: usize,
    ) -> PyResult<(u64, usize)> {
        let errors = ordinary_errors
            .checked_add(self.workspace.error_count)
            .ok_or_else(|| {
                crate::errors::NativeCountOverflowError::new_err(
                    "combined validation error count overflow",
                )
            })?;
        let retained = ordinary_samples
            .saturating_add(self.workspace.samples.len())
            .min(self.workspace.cap);
        Ok((errors, retained))
    }

    pub(crate) fn add_capacities(&self, output: &Bound<'_, PyDict>) -> PyResult<()> {
        let capacity = self.workspace.capacity;
        output.set_item("dataset_bytes", capacity.state)?;
        for (name, extra) in [
            ("managed_bytes", capacity.total),
            ("sample_bytes", capacity.samples),
            ("summary_bytes", capacity.summary),
        ] {
            if extra != 0 {
                let base = output
                    .get_item(name)?
                    .map_or(Ok(0), |value| value.extract::<usize>())?;
                output.set_item(name, base + extra)?;
            }
        }
        Ok(())
    }

    pub(crate) fn details(&self) -> Details<'_> {
        Details {
            cap: self.workspace.cap,
            plan: self.plan,
            samples: self.workspace.samples.iter().peekable(),
        }
    }
}

pub(crate) struct Details<'a> {
    cap: usize,
    plan: &'a Plan,
    samples: Peekable<Iter<'a, Sample>>,
}

impl Details<'_> {
    /// Output dataset samples before the next ordinary row. On equal rows,
    /// ordinary samples already own the first positions in the report.
    pub(crate) fn emit_before<'name>(
        &mut self,
        output: &Bound<'_, PyList>,
        row: Option<u64>,
        field_name: impl Fn(usize) -> Option<&'name str>,
    ) -> PyResult<bool> {
        while output.len() < self.cap
            && self
                .samples
                .peek()
                .is_some_and(|sample| row.is_none_or(|row| sample.row < row))
        {
            let sample = self.samples.next().expect("peeked dataset sample");
            let field = sample
                .field
                .and_then(&field_name)
                .map(licanius_core::BoundedText::<256>::new);
            output.append((
                sample.row,
                sample.field,
                field.as_ref().map(licanius_core::BoundedText::as_str),
                sample.code.as_str(),
                (),
                false,
                output.py().None(),
                self.plan.id(sample.rule),
            ))?;
        }
        Ok(output.len() < self.cap)
    }
}
