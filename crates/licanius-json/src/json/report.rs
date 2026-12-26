//! Python report construction at the binding boundary.
use crate::row_engine as licanius_core;

use std::mem::size_of;

use licanius_core::{BoundedText, CompiledSchema, ErrorCode};
use pyo3::prelude::*;
use pyo3::types::{PyList, PyTuple};

use super::nested::Workspace;
use crate::errors::NativeMemoryBudgetError;
use licanius_core::nested::{MAX_SCHEMA_DEPTH as MAX_PATH, NestedIssue, NestedSchema, Segment};

use super::validation::{JsonIssue, JsonWorkspace, PendingExtra};
use crate::reports::render_nested_issues;
use licanius_pyo3::wire::{ReportCapacities, ValidationWire};

pub(super) fn render(
    workspace: &JsonWorkspace,
    py: Python<'_>,
    schema: &CompiledSchema,
) -> PyResult<Py<PyTuple>> {
    let errors = PyList::empty(py);
    for issue in &workspace.samples {
        let field = if let Some(index) = issue.field_index {
            Some(BoundedText::<256>::new(
                &schema.fields()[index as usize].name,
            ))
        } else {
            issue
                .extra_name
                .map(|index| workspace.extra_names[index as usize].clone())
        };
        errors.append((
            issue.row,
            issue.field_index,
            field.map(|name| name.as_str().to_owned()),
            issue.code.as_str(),
        ))?;
    }
    let report_bytes = size_of::<JsonWorkspace>();
    let sample_bytes = workspace.samples.capacity() * size_of::<JsonIssue>();
    let extra_sample_bytes = workspace.pending_extras.capacity() * size_of::<PendingExtra>()
        + workspace.extra_names.capacity() * size_of::<BoundedText<256>>();
    let field_view_bytes = workspace.field_codes.capacity() * size_of::<Option<ErrorCode>>()
        + workspace.seen_fields.capacity() * size_of::<bool>();
    let conversion_bytes = workspace.output_bytes;
    let string_scratch_bytes = workspace.reader.string_scratch.capacity();
    let duplicate_key_bytes = workspace.reader.key_bytes();
    let parser_state_bytes = workspace.reader.frame_bytes() + workspace.exact_bytes;
    let text_scratch_bytes = workspace.pattern.bytes();
    let managed_bytes = workspace
        .checked_managed_bytes()
        .ok_or_else(|| NativeMemoryBudgetError::new_err("managed JSON workspace size overflow"))?;
    ValidationWire {
        rows: workspace.rows_examined,
        count: workspace.error_count,
        managed: managed_bytes,
        requested: 1,
        effective: usize::from(workspace.rows_examined != 0),
        layout: crate::REPORT_LAYOUT,
        capacities: ReportCapacities {
            summary: workspace.summary.bytes(),
            report: report_bytes,
            fields: field_view_bytes,
            samples: sample_bytes,
            extra_samples: extra_sample_bytes,
            conversion: conversion_bytes,
            json_strings: string_scratch_bytes,
            json_keys: duplicate_key_bytes,
            json_parser: parser_state_bytes,
            text: text_scratch_bytes,
            ..Default::default()
        },
    }
    .pack(
        errors,
        &[],
        workspace
            .summary
            .render(py, |i| Some(&schema.fields()[i].name))?,
        Some(&schema.report_capacities),
    )
}

pub(super) fn render_nested(
    py: Python<'_>,
    nested: &NestedSchema,
    workspace: &Workspace,
    predicates: Option<&licanius_core::predicate::Plan>,
) -> PyResult<Py<PyTuple>> {
    let full_sample_bytes = workspace.issues.capacity() * size_of::<NestedIssue>();
    let path_bytes = workspace.issues.capacity() * size_of::<[Segment; MAX_PATH]>();
    let member_span_bytes = workspace
        .member_span_bytes()
        .ok_or_else(|| NativeMemoryBudgetError::new_err("managed JSON workspace size overflow"))?;
    let predicate_bytes = workspace.predicate_bytes().ok_or_else(|| {
        NativeMemoryBudgetError::new_err("managed JSON predicate workspace size overflow")
    })?;
    let errors = render_nested_issues(py, nested, &workspace.issues, predicates)?;
    ValidationWire {
        rows: workspace.rows_examined,
        count: workspace.error_count,
        managed: workspace.managed_bytes,
        requested: 1,
        effective: usize::from(workspace.rows_examined != 0),
        layout: crate::REPORT_LAYOUT,
        capacities: ReportCapacities {
            summary: workspace.summary.bytes(),
            report: size_of::<Workspace>(),
            samples: full_sample_bytes - path_bytes,
            nested_path: path_bytes + workspace.path.capacity() * size_of::<Segment>(),
            json_members: member_span_bytes,
            predicates: predicate_bytes,
            conversion: workspace.output_scratch,
            text: workspace.pattern.bytes(),
            json_strings: workspace.reader.string_scratch.capacity(),
            json_keys: workspace.reader.key_bytes(),
            json_parser: workspace.reader.frame_bytes() + workspace.exact_bytes,
            ..Default::default()
        },
    }
    .pack(
        errors,
        &[],
        workspace
            .summary
            .render(py, |i| nested.root_field_name(i))?,
        None,
    )
}
