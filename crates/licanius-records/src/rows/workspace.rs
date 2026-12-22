//! Checked reservation and bounded diagnostics for a Python row call.
use crate::row_engine as licanius_core;
use licanius_core::{
    BoundedText, CompiledSchema, CoreError, ErrorCode, FailureCounts, checked_count_add,
    prefix_has_room,
};
use pyo3::prelude::*;
use pyo3::types::{PyList, PyString, PyTuple};
use std::mem::size_of;

use crate::reports::render_failure_summary;
use licanius_core::exact::{Component, Finding};
use licanius_core::nested::CapturedName;
use licanius_core::text_conversion::HostConverted;
use licanius_pyo3::text::{SHORT_TEXT_POINTS, TextScratch, UnicodeScratch};
use licanius_pyo3::wire::{ReportCapacities, ValidationWire};

#[derive(Clone, Copy)]
pub(crate) enum RowWorkspaceMode {
    Report,
    Normalize,
}

#[derive(Clone)]
pub(super) struct RowIssue {
    pub(super) row: u64,
    pub(super) field_index: Option<u32>,
    pub(super) extra_name: Option<u32>,
    pub(super) finding: Finding,
}

// The flat columns heap ranks one primary finding per cell. Distinct
// findings therefore always have distinct (row, field) coordinates.
impl Ord for RowIssue {
    fn cmp(&self, other: &Self) -> std::cmp::Ordering {
        (self.row, self.field_index).cmp(&(other.row, other.field_index))
    }
}

impl PartialOrd for RowIssue {
    fn partial_cmp(&self, other: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(other))
    }
}

impl PartialEq for RowIssue {
    fn eq(&self, other: &Self) -> bool {
        self.cmp(other).is_eq()
    }
}

impl Eq for RowIssue {}

// One byte per field preserves the reservation for existing wide row schemas.
#[derive(Clone, Copy)]
pub(super) struct FieldFinding(u8);

impl FieldFinding {
    const CODE_BITS: u8 = 5;
    const CODE_MASK: u8 = (1 << Self::CODE_BITS) - 1;
    // A flat field never has a predicate or a component on a name error.
    // Reserve an otherwise unused slot without widening every field.
    pub(super) const FORBIDDEN: Self = Self(u8::MAX);
    const MISSING: Self = Self(ErrorCode::MissingField as u8);

    pub(super) fn new(finding: Option<Finding>) -> Self {
        // This compact slot stores ordinary flat field findings. Predicate
        // findings are carried separately by the scoped diagnostics.
        const { assert!(ErrorCode::InvalidUuid as u8 <= FieldFinding::CODE_MASK) };
        const { assert!((Component::Nanoseconds as u8) <= (u8::MAX >> FieldFinding::CODE_BITS)) };
        Self(finding.map_or(0, |finding| {
            debug_assert!((finding.code as u8) <= Self::CODE_MASK);
            let component = finding.component.map_or(0, |component| component as u8);
            (component << Self::CODE_BITS) | finding.code as u8
        }))
    }

    pub(super) fn is_forbidden(self) -> bool {
        self.0 == Self::FORBIDDEN.0
    }

    pub(super) fn get(self) -> Option<Finding> {
        if self.is_forbidden() {
            return Some(ErrorCode::ForbiddenName.into());
        }
        ErrorCode::from_tag(self.0 & Self::CODE_MASK).map(|code| Finding {
            code,
            component: Component::from_tag(self.0 >> Self::CODE_BITS),
        })
    }
}

pub(super) struct RowCounters {
    pub(super) rows_examined: u64,
    pub(super) error_count: u64,
}

pub(super) struct RowWorkspace<const POINTS: usize> {
    pub(super) text: UnicodeScratch<POINTS>,
    pub(super) counters: RowCounters,
    pub(super) summary: Option<FailureCounts>,
    pub(super) samples: Vec<RowIssue>,
    pub(super) extras: Vec<RowIssue>,
    pub(super) codes: Vec<FieldFinding>,
    pub(super) extra_names: Vec<BoundedText<256>>,
    pub(super) conversions: Vec<Option<HostConverted>>,
    pub(super) managed_bytes: usize,
    pub(super) wide_key_reuse: bool,
}

impl<const POINTS: usize> RowWorkspace<POINTS> {
    pub(super) fn try_new(
        schema: &CompiledSchema,
        layout: RowWorkspaceLayout,
    ) -> Result<Self, CoreError> {
        let field_count = layout.field_count;
        let text =
            UnicodeScratch::try_new(schema.max_pattern_states(), schema.max_staging_bytes())?;
        let mut samples = Vec::new();
        samples
            .try_reserve_exact(layout.max_errors)
            .map_err(|_| CoreError::Reservation("could not reserve row error samples"))?;
        let mut extras = Vec::new();
        extras
            .try_reserve_exact(layout.extra_capacity)
            .map_err(|_| CoreError::Reservation("could not reserve row extra-key samples"))?;
        let mut codes = Vec::new();
        codes
            .try_reserve_exact(layout.field_capacity)
            .map_err(|_| CoreError::Reservation("could not reserve row field slots"))?;
        codes.resize(layout.field_capacity, FieldFinding::MISSING);
        let mut extra_names = Vec::new();
        extra_names
            .try_reserve_exact(layout.extra_capacity)
            .map_err(|_| CoreError::Reservation("could not reserve extra-key names"))?;
        let mut conversions = Vec::new();
        if matches!(layout.mode, RowWorkspaceMode::Normalize) {
            conversions
                .try_reserve_exact(layout.conversion_capacity)
                .map_err(|_| CoreError::Reservation("could not reserve row conversion slots"))?;
            conversions.resize_with(field_count, || None);
        }
        let summary = if layout.summarize {
            Some(FailureCounts::try_new(field_count, true)?)
        } else {
            None
        };
        let managed_bytes = size_of::<Self>()
            .checked_add(
                samples
                    .capacity()
                    .checked_mul(size_of::<RowIssue>())
                    .ok_or(CoreError::WorkspaceOverflow)?,
            )
            .and_then(|value| {
                value
                    .checked_add(extras.capacity().checked_mul(size_of::<RowIssue>())?)
                    .and_then(|value| {
                        value.checked_add(
                            extra_names
                                .capacity()
                                .checked_mul(size_of::<BoundedText<256>>())?,
                        )
                    })
            })
            .and_then(|value| {
                value.checked_add(codes.capacity().checked_mul(size_of::<FieldFinding>())?)
            })
            .and_then(|value| {
                value.checked_add(
                    conversions
                        .capacity()
                        .checked_mul(size_of::<Option<HostConverted>>())?,
                )
            })
            .and_then(|n| n.checked_add(summary.as_ref().map_or(0, FailureCounts::bytes)))
            .and_then(|bytes| bytes.checked_add(text.bytes()))
            .and_then(|bytes| bytes.checked_add(layout.exact_arithmetic_bytes))
            .ok_or(CoreError::WorkspaceOverflow)?;
        Ok(Self {
            text,
            counters: RowCounters {
                rows_examined: 0,
                error_count: 0,
            },
            summary,
            samples,
            extras,
            codes,
            extra_names,
            conversions,
            managed_bytes,
            wide_key_reuse: false,
        })
    }

    pub(super) fn record(&mut self, max_errors: usize, issue: RowIssue) -> Result<(), CoreError> {
        self.counters.error_count = checked_count_add(self.counters.error_count, 1)
            .ok_or(CoreError::CountOverflow("validation error count overflow"))?;
        if prefix_has_room(self.samples.len(), max_errors) {
            self.samples.push(issue);
        }
        Ok(())
    }

    pub(super) fn clear_row(&mut self, output: bool) {
        self.codes.fill(FieldFinding::MISSING);
        if output {
            self.conversions.fill(None);
        }
        self.extras.clear();
    }

    pub(super) fn extra_sample(
        &mut self,
        max_errors: usize,
        row: u64,
        key: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<()> {
        if !prefix_has_room(self.samples.len(), max_errors)
            || !prefix_has_room(self.extras.len(), max_errors - self.samples.len())
        {
            return Ok(());
        }
        let extra_name = if let Some(key) = key {
            let (name, _) = bounded_extra_name(key.cast_exact::<PyString>()?)?;
            let index = self.extra_names.len() as u32;
            self.extra_names.push(BoundedText::new(name.display()));
            Some(index)
        } else {
            None
        };
        self.extras.push(RowIssue {
            row,
            field_index: None,
            extra_name,
            finding: if key.is_some() {
                ErrorCode::ExtraField
            } else {
                ErrorCode::InvalidKey
            }
            .into(),
        });
        Ok(())
    }
}

#[derive(Clone, Copy)]
pub(crate) struct RowWorkspaceLayout {
    max_errors: usize,
    field_count: usize,
    field_capacity: usize,
    extra_capacity: usize,
    conversion_capacity: usize,
    mode: RowWorkspaceMode,
    summarize: bool,
    pub(crate) report_bytes: usize,
    pub(crate) field_slot_bytes: usize,
    pub(crate) sample_bytes: usize,
    pub(crate) extra_sample_bytes: usize,
    pub(crate) conversion_bytes: usize,
    pub(crate) summary_bytes: usize,
    pub(crate) text_scratch_bytes: usize,
    pub(crate) exact_arithmetic_bytes: usize,
    pub(crate) required_bytes: usize,
}

impl RowWorkspaceLayout {
    pub(crate) fn new(
        schema: &CompiledSchema,
        max_errors: usize,
        mode: RowWorkspaceMode,
        summarize: bool,
        prebound_columns: bool,
    ) -> Result<Self, CoreError> {
        let field_count = schema.fields().len();
        let text_scratch_bytes =
            TextScratch::required_bytes(schema.max_pattern_states(), schema.max_staging_bytes())
                .ok_or(CoreError::WorkspaceOverflow)?;
        let report_bytes = if prebound_columns {
            size_of::<RowWorkspace<0>>()
        } else {
            size_of::<RowWorkspace<SHORT_TEXT_POINTS>>()
        };
        let exact_arithmetic_bytes = licanius_core::exact::arithmetic_bytes(schema);
        // Column scans count each cell immediately and retain the bounded
        // prefix in the sample heap, so no per-field finding array is needed.
        let field_capacity = if prebound_columns { 0 } else { field_count };
        let field_slot_bytes = field_capacity
            .checked_mul(size_of::<FieldFinding>())
            .ok_or(CoreError::WorkspaceOverflow)?;
        let sample_bytes = max_errors
            .checked_mul(size_of::<RowIssue>())
            .ok_or(CoreError::WorkspaceOverflow)?;
        let extra_capacity = if prebound_columns { 0 } else { max_errors };
        let extra_sample_bytes = extra_capacity
            .checked_mul(size_of::<BoundedText<256>>() + size_of::<RowIssue>())
            .ok_or(CoreError::WorkspaceOverflow)?;
        let conversion_bytes = if matches!(mode, RowWorkspaceMode::Normalize) {
            field_count
                .checked_mul(size_of::<Option<HostConverted>>())
                .ok_or(CoreError::WorkspaceOverflow)?
        } else {
            0
        };
        let summary_bytes = if summarize {
            FailureCounts::required_bytes(field_count, true)?
        } else {
            0
        };
        let required_bytes = report_bytes
            .checked_add(field_slot_bytes)
            .and_then(|value| value.checked_add(sample_bytes))
            .and_then(|value| value.checked_add(extra_sample_bytes))
            .and_then(|value| value.checked_add(conversion_bytes))
            .and_then(|value| value.checked_add(summary_bytes))
            .and_then(|value| value.checked_add(text_scratch_bytes))
            .and_then(|value| value.checked_add(exact_arithmetic_bytes))
            .ok_or(CoreError::WorkspaceOverflow)?;
        Ok(Self {
            max_errors,
            field_count,
            field_capacity,
            extra_capacity,
            conversion_capacity: if matches!(mode, RowWorkspaceMode::Normalize) {
                field_count
            } else {
                0
            },
            mode,
            summarize,
            report_bytes,
            field_slot_bytes,
            sample_bytes,
            extra_sample_bytes,
            conversion_bytes,
            summary_bytes,
            text_scratch_bytes,
            exact_arithmetic_bytes,
            required_bytes,
        })
    }
}

/// Capture a bounded name and report whether Unicode replacement was needed.
pub(super) fn bounded_extra_name(key: &Bound<'_, PyString>) -> PyResult<(CapturedName, bool)> {
    let length = key.as_any().len()?;
    let mut bytes = [0; 260];
    let mut written = 0;
    let mut lossy = false;
    for index in 0..length {
        // SAFETY: this is a live exact str and the index is within its length.
        let point = unsafe { pyo3::ffi::PyUnicode_ReadChar(key.as_ptr(), index as isize) };
        if point == u32::MAX {
            return Err(PyErr::fetch(key.py()));
        }
        let character = char::from_u32(point).unwrap_or_else(|| {
            lossy = true;
            char::REPLACEMENT_CHARACTER
        });
        written += character.encode_utf8(&mut bytes[written..]).len();
        if written > 256 {
            break;
        }
    }
    let text = std::str::from_utf8(&bytes[..written])
        .map_err(|_| pyo3::exceptions::PyValueError::new_err("invalid encoded diagnostic key"))?;
    Ok((CapturedName::new(text), lossy))
}

pub(super) fn render_row_report<const POINTS: usize>(
    py: Python<'_>,
    workspace: &RowWorkspace<POINTS>,
    schema: &CompiledSchema,
    managed_bytes: usize,
) -> PyResult<Py<PyTuple>> {
    let errors = PyList::empty(py);
    for issue in &workspace.samples {
        if let Some(index) = issue.field_index {
            let field = BoundedText::<256>::new(&schema.fields()[index as usize].name);
            if let Some(component) = issue.finding.component {
                errors.append((
                    issue.row,
                    issue.field_index,
                    field.as_str(),
                    issue.finding.code.as_str(),
                    py.None(),
                    false,
                    component.as_str(),
                ))?;
            } else {
                errors.append((
                    issue.row,
                    issue.field_index,
                    field.as_str(),
                    issue.finding.code.as_str(),
                ))?;
            }
        } else {
            let field = issue
                .extra_name
                .map(|index| workspace.extra_names[index as usize].as_str());
            errors.append((
                issue.row,
                issue.field_index,
                field,
                issue.finding.code.as_str(),
            ))?;
        }
    }
    let summary = workspace
        .summary
        .as_ref()
        .map(|summary| {
            render_failure_summary(py, summary, |index| {
                schema.fields().get(index).map(|field| field.name.as_str())
            })
        })
        .transpose()?;
    ValidationWire {
        rows: workspace.counters.rows_examined,
        count: workspace.counters.error_count,
        managed: managed_bytes,
        requested: 1,
        effective: usize::from(workspace.counters.rows_examined != 0),
        layout: crate::REPORT_LAYOUT,
        capacities: ReportCapacities {
            report: size_of::<RowWorkspace<POINTS>>(),
            fields: workspace.codes.capacity() * size_of::<FieldFinding>(),
            samples: workspace.samples.capacity() * size_of::<RowIssue>(),
            extra_samples: workspace.extras.capacity() * size_of::<RowIssue>()
                + workspace.extra_names.capacity() * size_of::<BoundedText<256>>(),
            conversion: workspace.conversions.capacity() * size_of::<Option<HostConverted>>(),
            exact_arithmetic: licanius_core::exact::arithmetic_bytes(schema),
            text: workspace.text.bytes(),
            summary: workspace
                .summary
                .as_ref()
                .map_or(0, |counts| counts.bytes()),
            ..Default::default()
        },
    }
    .pack(errors, &[], summary, Some(&schema.report_capacities))
}
