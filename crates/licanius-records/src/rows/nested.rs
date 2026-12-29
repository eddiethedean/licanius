//! Recursive fixed-schema Python row validation for Phase 0.7.
use crate::row_engine as licanius_core;

use std::mem::size_of;

use licanius_core::nested::{Field, MAX_SCHEMA_DEPTH, NestedIssue, NestedSchema, Node, Segment};
use licanius_core::predicate::{Capture, Operand, Scope, representation_failure};
use licanius_core::{CompiledSchema, ErrorCode, FailureCounts, ScalarValue};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDict, PyInt, PyList, PyString, PyTuple};
use std::cmp::Ordering;

use super::workspace::bounded_extra_name;
use super::{RowInput, RowRule, RowValidationConfig, lookup_key};
use crate::errors::{
    NativeCountOverflowError, NativeUnsupportedInputError, internal_error, memory_budget_error,
};
use crate::reports::render_nested_issues;
use licanius_core::exact::Finding;
use licanius_pyo3::text::{SHORT_TEXT_POINTS, TextScratch, UnicodeScratch};
use licanius_pyo3::wire::{ReportCapacities, ValidationWire};

const PATH_CAPACITY: usize = MAX_SCHEMA_DEPTH;
type MatchedItems<'py> = [Option<Bound<'py, PyAny>>; 2];

enum PendingExtra {
    Name(Py<PyString>),
    InvalidKey,
}

struct DictEntry {
    value: Py<PyAny>,
    replacement: Option<Py<PyAny>>,
}

type RowOperand = Operand<Py<PyAny>>;

struct Workspace<const POINTS: usize> {
    issues: Vec<NestedIssue>,
    path: Vec<Segment>,
    pending: Vec<PendingExtra>,
    slots: Vec<Option<DictEntry>>,
    row_operands: Vec<RowOperand>,
    item_operands: Vec<RowOperand>,
    predicate_bytes: usize,
    counts: Option<FailureCounts>,
    text: UnicodeScratch<POINTS>,
    error_count: u64,
    rows_examined: u64,
    max_errors: usize,
    managed_bytes: usize,
    predicates: bool,
}

pub(crate) struct WorkspaceLayout {
    pub(crate) required_bytes: usize,
    pub(crate) report_bytes: usize,
    pub(crate) field_slot_bytes: usize,
    pub(crate) sample_bytes: usize,
    pub(crate) extra_sample_bytes: usize,
    pub(crate) summary_bytes: usize,
    pub(crate) text_scratch_bytes: usize,
    pub(crate) exact_arithmetic_bytes: usize,
    pub(crate) predicate_bytes: usize,
    sample_capacity: usize,
    path_capacity: usize,
    extra_capacity: usize,
    field_capacity: usize,
    operand_slots: (usize, usize),
}

pub(crate) struct NestedRows<'a>(pub(crate) &'a NestedSchema);

impl NestedRows<'_> {
    pub(crate) fn validate(
        &self,
        input: RowInput<'_, '_>,
        config: RowValidationConfig<'_>,
        coerce: bool,
    ) -> PyResult<Py<PyTuple>> {
        self.run(input, config, coerce, None, None)
            .map(|(report, _)| report)
    }

    pub(crate) fn normalize<'py>(
        &self,
        rows: &Bound<'py, PyList>,
        max_rows: Option<usize>,
        config: RowValidationConfig<'_>,
    ) -> PyResult<(Py<PyTuple>, Option<Py<PyList>>)> {
        self.run(
            RowInput::Many {
                rows: rows.as_any(),
                max_rows,
            },
            config,
            true,
            Some(rows),
            None,
        )
    }

    pub(crate) fn normalize_stream<'py>(
        &self,
        input: RowInput<'_, 'py>,
        config: RowValidationConfig<'_>,
        coerce: bool,
        emit: &Bound<'py, PyAny>,
    ) -> PyResult<Py<PyTuple>> {
        self.run(input, config, coerce, None, Some(emit))
            .map(|(report, _)| report)
    }

    pub(crate) fn estimate_workspace(
        &self,
        compiled: &CompiledSchema,
        cap: usize,
        summarize: bool,
        prebound_columns: bool,
    ) -> PyResult<WorkspaceLayout> {
        let report = if prebound_columns {
            size_of::<Workspace<0>>()
        } else {
            size_of::<Workspace<SHORT_TEXT_POINTS>>()
        };
        let path_capacity = if compiled.predicates().is_some() {
            PATH_CAPACITY
        } else {
            path_slots(cap)
        };
        let samples = cap
            .checked_mul(size_of::<NestedIssue>())
            .and_then(|bytes| bytes.checked_add(path_capacity * size_of::<Segment>()))
            .ok_or_else(|| schema_error("nested workspace size overflow"))?;
        let extra_frames = if prebound_columns {
            // Top-level names were checked before the scan. Below the root,
            // at most one container per level can have deferred extras.
            self.0.max_container_depth() - 1
        } else {
            MAX_SCHEMA_DEPTH
        };
        let extra_capacity = cap
            .checked_mul(extra_frames)
            .ok_or_else(|| schema_error("nested workspace size overflow"))?;
        let extras = extra_capacity
            .checked_mul(size_of::<PendingExtra>())
            .ok_or_else(|| schema_error("nested workspace size overflow"))?;
        // Ordered columns supply the root cells and take replacements in place.
        // Only nested dictionaries need native slots.
        let field_capacity = if prebound_columns {
            self.0
                .max_active_slots()
                .checked_sub(self.0.root_field_count())
                .ok_or_else(|| schema_error("invalid root slot count"))?
        } else {
            self.0.max_active_slots()
        };
        let field_slots = field_capacity
            .checked_mul(size_of::<Option<DictEntry>>())
            .ok_or_else(|| schema_error("nested workspace size overflow"))?;
        let summary = if summarize {
            FailureCounts::required_bytes(self.0.root_field_count(), true).map_err(schema_error)?
        } else {
            0
        };
        let text = TextScratch::required_bytes(
            compiled.max_pattern_states(),
            compiled.max_staging_bytes(),
        )
        .ok_or_else(|| schema_error("nested text workspace size overflow"))?;
        let exact_arithmetic = licanius_core::exact::arithmetic_bytes(compiled);
        let operand_slots = compiled
            .predicates()
            .map_or((0, 0), |plan| plan.host_operand_slots());
        let predicate_bytes = operand_bytes(compiled, operand_slots)
            .ok_or_else(|| schema_error("nested predicate workspace size overflow"))?;
        let required = [
            report,
            samples,
            extras,
            field_slots,
            summary,
            text,
            exact_arithmetic,
            predicate_bytes,
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
        .ok_or_else(|| schema_error("nested workspace size overflow"))?;
        Ok(WorkspaceLayout {
            required_bytes: required,
            report_bytes: report,
            field_slot_bytes: field_slots,
            sample_bytes: samples,
            extra_sample_bytes: extras,
            summary_bytes: summary,
            text_scratch_bytes: text,
            exact_arithmetic_bytes: exact_arithmetic,
            predicate_bytes,
            sample_capacity: cap,
            path_capacity,
            extra_capacity,
            field_capacity,
            operand_slots,
        })
    }

    #[allow(clippy::too_many_arguments)]
    fn run<'py>(
        &self,
        input: RowInput<'_, 'py>,
        config: RowValidationConfig<'_>,
        coerce: bool,
        output_source: Option<&Bound<'py, PyList>>,
        emit: Option<&Bound<'py, PyAny>>,
    ) -> PyResult<(Py<PyTuple>, Option<Py<PyList>>)> {
        if config.prebound_columns {
            self.run_with_text::<0>(input, config, coerce, output_source, emit)
        } else {
            self.run_with_text::<SHORT_TEXT_POINTS>(input, config, coerce, output_source, emit)
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn run_with_text<'py, const POINTS: usize>(
        &self,
        input: RowInput<'_, 'py>,
        config: RowValidationConfig<'_>,
        coerce: bool,
        output_source: Option<&Bound<'py, PyList>>,
        mut emit: Option<&Bound<'py, PyAny>>,
    ) -> PyResult<(Py<PyTuple>, Option<Py<PyList>>)> {
        let output = output_source.is_some() || (coerce && emit.is_some());
        let py = input.source().py();
        let exact_list = input.preflight()?;
        let plan = self.estimate_workspace(
            config.schema,
            config.max_errors,
            config.summarize,
            config.prebound_columns,
        )?;
        if plan.required_bytes > config.memory_budget {
            return Err(memory_budget_error(
                py,
                plan.required_bytes,
                config.memory_budget,
            ));
        }
        let mut workspace = Workspace::<POINTS>::new(py, self.0, config, plan)?;
        let mut staged: Option<Bound<'py, PyList>> = None;
        let mut next = input.open(exact_list.is_some())?;
        let mut row_number = 0usize;
        while let Some(row) = input.next(&mut next, row_number)? {
            let mut active = [0usize; MAX_SCHEMA_DEPTH];
            let mut normalized = None;
            let build_output = output && workspace.error_count == 0;
            if config.prebound_columns {
                if coerce {
                    self.scan_columns::<true, POINTS>(&row, config, &mut workspace, build_output)?;
                } else {
                    self.scan_columns::<false, POINTS>(&row, config, &mut workspace, false)?;
                }
            } else if let Ok(dictionary) = row.cast_exact::<PyDict>() {
                let (valid, replacement) = match (coerce, build_output) {
                    (true, true) => self.scan_struct::<true, true, POINTS>(
                        self.0.root(),
                        dictionary,
                        None,
                        0,
                        0,
                        &mut active,
                        config,
                        &mut workspace,
                        true,
                    )?,
                    (true, false) => self.scan_struct::<true, false, POINTS>(
                        self.0.root(),
                        dictionary,
                        None,
                        0,
                        0,
                        &mut active,
                        config,
                        &mut workspace,
                        false,
                    )?,
                    (false, true) => self.scan_struct::<false, true, POINTS>(
                        self.0.root(),
                        dictionary,
                        None,
                        0,
                        0,
                        &mut active,
                        config,
                        &mut workspace,
                        true,
                    )?,
                    (false, false) => self.scan_struct::<false, false, POINTS>(
                        self.0.root(),
                        dictionary,
                        None,
                        0,
                        0,
                        &mut active,
                        config,
                        &mut workspace,
                        false,
                    )?,
                };
                if valid {
                    normalized = replacement;
                }
            } else {
                workspace.record(None, ErrorCode::InvalidRow, 0)?;
            }
            workspace.rows_examined = workspace
                .rows_examined
                .checked_add(1)
                .ok_or_else(|| NativeCountOverflowError::new_err("row count overflow"))?;
            if let Some(callback) = emit {
                if workspace.error_count == 0 {
                    let value = normalized.as_ref().map_or(&row, |value| value.bind(py));
                    if !callback.call1((value,))?.is_truthy()? {
                        emit = None;
                    }
                } else {
                    callback.call1((py.None(),))?;
                    emit = None;
                }
            }
            if output_source.is_some() && build_output && workspace.error_count == 0 {
                if let Some(replacement) = normalized {
                    if staged.is_none() {
                        let copy = PyList::empty(py);
                        if let Some(source) = &output_source {
                            for prefix in 0..row_number {
                                copy.append(source.get_item(prefix)?)?;
                            }
                        }
                        staged = Some(copy);
                    }
                    staged
                        .as_ref()
                        .ok_or_else(|| internal_error("normalized list was not staged"))?
                        .append(replacement.bind(py))?;
                } else if let Some(copy) = &staged {
                    copy.append(&row)?;
                }
            } else if workspace.error_count != 0 {
                staged = None;
            }
            // Drop field references before the producer is asked for another row.
            workspace.slots.fill_with(|| None);
            row_number = row_number
                .checked_add(1)
                .ok_or_else(|| NativeCountOverflowError::new_err("row count overflow"))?;
        }
        let report = self.report(py, &workspace, config.schema)?;
        let output_rows = if workspace.error_count == 0 {
            staged.or_else(|| output_source.cloned()).map(Bound::unbind)
        } else {
            None
        };
        Ok((report, output_rows))
    }

    /// Scan the private ordered root directly. Only nested containers use
    /// dictionary lookup. An invalid embedded cell carries a pass-local marker
    /// so its missing finding can be translated at the original position.
    fn scan_columns<const COERCE: bool, const POINTS: usize>(
        &self,
        row: &Bound<'_, PyAny>,
        config: RowValidationConfig<'_>,
        workspace: &mut Workspace<POINTS>,
        build_output: bool,
    ) -> PyResult<()> {
        let Node::Struct { fields, .. } = self.0.root() else {
            return Err(internal_error("expected a columns root"));
        };
        let (values, missing) = if let Ok(pair) = row.cast_exact::<PyTuple>() {
            (
                pair.get_item(0)?.cast_into_exact::<PyList>()?,
                Some(pair.get_item(1)?),
            )
        } else {
            (row.cast_exact::<PyList>()?.clone(), None)
        };
        if values.len() != fields.len() {
            return Err(internal_error("column row width does not match the plan"));
        }
        let mut active = [0usize; MAX_SCHEMA_DEPTH];
        let position = workspace.issues.len();
        for (index, field) in fields.iter().enumerate() {
            let value = values.get_item(index)?;
            workspace.descend(0, Segment::Field(field.name_id))?;
            let root = Some(index as u32);
            if missing.as_ref().is_some_and(|marker| value.is(marker)) {
                workspace.record(root, ErrorCode::MissingField, 1)?;
                continue;
            }
            let (_, replacement) = self.scan_field::<COERCE, COERCE, POINTS>(
                &field.node,
                &value,
                root,
                1,
                0,
                &mut active,
                config,
                workspace,
                build_output && workspace.error_count == 0,
            )?;
            if let Some(item) = replacement {
                values.set_item(index, item)?;
            }
        }
        if let Some(plan) = config.schema.predicates() {
            workspace.finish_predicates(row.py(), plan.row(), None, 0, position)?;
        }
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    fn scan_struct<const COERCE: bool, const OUTPUT: bool, const POINTS: usize>(
        &self,
        node: &Node,
        value: &Bound<'_, PyDict>,
        root_field: Option<u32>,
        path_len: usize,
        slot_start: usize,
        active: &mut [usize; MAX_SCHEMA_DEPTH],
        config: RowValidationConfig<'_>,
        workspace: &mut Workspace<POINTS>,
        build_output: bool,
    ) -> PyResult<(bool, Option<Py<PyAny>>)> {
        let Node::Struct {
            fields,
            lookup,
            max_key_chars,
            ..
        } = node
        else {
            return Err(internal_error("expected a compiled nested struct"));
        };
        enter_container(value.as_ptr() as usize, active, path_len)?;
        // A matching singleton has no siblings to reorder or extras to defer.
        // Keep the dedicated path for singleton dictionaries without predicates.
        if !OUTPUT
            && config.schema.predicates().is_none()
            && let [field] = fields.as_slice()
            && value.len() == 1
            && let Some((key, item)) = value.iter().next()
            && let Ok(key) = key.cast_exact::<PyString>()
            && lookup_key(key, *max_key_chars, |name| {
                (name == self.0.name(field.name_id)).then_some(0)
            })?
            .is_some()
        {
            workspace.descend(path_len, Segment::Field(field.name_id))?;
            let result = self.scan_node::<COERCE, OUTPUT, POINTS>(
                &field.node,
                &item,
                root_field.or(Some(0)),
                path_len + 1,
                slot_start + 1,
                active,
                config,
                workspace,
                false,
            );
            leave_container(active, path_len);
            return result;
        }
        let scope = config.schema.predicates().and_then(|plan| {
            if path_len == 0 {
                Some(plan.row())
            } else {
                plan.item(&workspace.path[..path_len])
            }
        });
        let position = workspace.issues.len();
        // Prove the layout before updating findings or predicate operands.
        // Keep strong references across recursion and release the iterator first.
        if !OUTPUT && let Some(items) = self.match_items(fields, value, *max_key_chars)? {
            let mut valid = true;
            for (index, (field, item)) in fields.iter().zip(items.into_iter().flatten()).enumerate()
            {
                workspace.descend(path_len, Segment::Field(field.name_id))?;
                valid &= self
                    .scan_field::<COERCE, OUTPUT, POINTS>(
                        &field.node,
                        &item,
                        root_field.or(Some(index as u32)),
                        path_len + 1,
                        slot_start + fields.len(),
                        active,
                        config,
                        workspace,
                        false,
                    )?
                    .0;
            }
            if let Some(scope) = scope {
                valid &= workspace.finish_predicates(
                    value.py(),
                    scope,
                    root_field,
                    path_len,
                    position,
                )?;
            }
            leave_container(active, path_len);
            return Ok((valid, None));
        }
        for slot in workspace
            .slots
            .iter_mut()
            .skip(slot_start)
            .take(fields.len())
        {
            *slot = None;
        }
        let pending_start = workspace.pending.len();
        let pending_limit = workspace.max_errors - workspace.issues.len();
        let mut valid = true;
        for (ordinal, (key, item)) in value.iter().enumerate() {
            let exact_string = key.cast_exact::<PyString>().ok();
            let found = if let Some(key) = exact_string {
                lookup_key(key, *max_key_chars, |name| {
                    if fields
                        .get(ordinal)
                        .is_some_and(|field| self.0.name(field.name_id) == name)
                    {
                        Some(ordinal)
                    } else {
                        lookup.get(name).copied()
                    }
                })?
            } else {
                None
            };
            if let Some(index) = found {
                let Some(slot) = workspace.slots.get_mut(slot_start + index) else {
                    return Err(memory_budget_error(
                        value.py(),
                        workspace.managed_bytes + size_of::<DictEntry>(),
                        config.memory_budget,
                    ));
                };
                *slot = Some(DictEntry {
                    value: item.unbind(),
                    replacement: None,
                });
            } else {
                if path_len == 0 && config.prebound_columns {
                    return Err(internal_error("unexpected key in a bound column row"));
                }
                let code = if exact_string.is_some() {
                    ErrorCode::ExtraField
                } else {
                    ErrorCode::InvalidKey
                };
                workspace.count(None, code)?;
                if workspace.pending.len() - pending_start < pending_limit {
                    // Declared children precede extras and may fill the cap.
                    // Save only the key needed to render an eligible extra.
                    let pending = match exact_string {
                        Some(name) => PendingExtra::Name(name.clone().unbind()),
                        None => PendingExtra::InvalidKey,
                    };
                    if workspace.pending.len() == workspace.pending.capacity() {
                        return Err(internal_error("nested extra reservation exhausted"));
                    }
                    workspace.pending.push(pending);
                }
                valid = false;
            }
        }
        let mut any_changed = false;
        for (index, field) in fields.iter().enumerate() {
            workspace.descend(path_len, Segment::Field(field.name_id))?;
            let child_root = root_field.or(Some(index as u32));
            let slot_index = slot_start + index;
            let Some(mut entry) = workspace.slots[slot_index].take() else {
                workspace.record(child_root, ErrorCode::MissingField, path_len + 1)?;
                valid = false;
                continue;
            };
            let (child_valid, replacement) = self.scan_field::<COERCE, OUTPUT, POINTS>(
                &field.node,
                entry.value.bind(value.py()),
                child_root,
                path_len + 1,
                slot_start + fields.len(),
                active,
                config,
                workspace,
                build_output && valid,
            )?;
            valid &= child_valid;
            if let Some(replacement) = replacement {
                entry.replacement = Some(replacement);
                any_changed = true;
            }
            if OUTPUT {
                workspace.slots[slot_index] = Some(entry);
            }
        }
        workspace.retain_extras(pending_start, root_field, path_len, value.py())?;
        if let Some(scope) = scope {
            valid &=
                workspace.finish_predicates(value.py(), scope, root_field, path_len, position)?;
        }
        leave_container(active, path_len);
        if !valid || !build_output || !any_changed {
            return Ok((valid, None));
        }
        let rebuilt = PyDict::new(value.py());
        for (key, item) in value.iter() {
            let index = if let Ok(key) = key.cast_exact::<PyString>() {
                lookup_key(key, *max_key_chars, |name| lookup.get(name).copied())?
            } else {
                None
            };
            let replacement = index.and_then(|index| {
                workspace.slots[slot_start + index]
                    .as_ref()?
                    .replacement
                    .as_ref()
            });
            if let Some(replacement) = replacement {
                rebuilt.set_item(&key, replacement.bind(value.py()))?;
            } else {
                rebuilt.set_item(&key, &item)?;
            }
        }
        Ok((true, Some(rebuilt.into_any().unbind())))
    }

    #[inline]
    fn match_items<'py>(
        &self,
        fields: &[Field],
        value: &Bound<'py, PyDict>,
        max_key_chars: usize,
    ) -> PyResult<Option<MatchedItems<'py>>> {
        if !matches!(fields.len(), 1 | 2) || value.len() != fields.len() {
            return Ok(None);
        }
        let mut entries = value.iter();
        let Some((key, first)) = entries.next() else {
            return Ok(None);
        };
        let Ok(key) = key.cast_exact::<PyString>() else {
            return Ok(None);
        };
        let Some(index) = lookup_key(key, max_key_chars, |name| {
            if name == self.0.name(fields[0].name_id) {
                Some(0)
            } else if fields.len() == 2 && name == self.0.name(fields[1].name_id) {
                Some(1)
            } else {
                None
            }
        })?
        else {
            return Ok(None);
        };
        if fields.len() == 1 {
            return Ok(entries.next().is_none().then_some([Some(first), None]));
        }
        let Some((key, second)) = entries.next() else {
            return Ok(None);
        };
        let Ok(key) = key.cast_exact::<PyString>() else {
            return Ok(None);
        };
        let other = &fields[1 - index];
        if lookup_key(key, max_key_chars, |name| {
            (name == self.0.name(other.name_id)).then_some(0)
        })?
        .is_none()
            || entries.next().is_some()
        {
            return Ok(None);
        }
        Ok(Some(if index == 0 {
            [Some(first), Some(second)]
        } else {
            [Some(second), Some(first)]
        }))
    }

    #[allow(clippy::too_many_arguments)]
    fn scan_field<const COERCE: bool, const OUTPUT: bool, const POINTS: usize>(
        &self,
        node: &Node,
        value: &Bound<'_, PyAny>,
        root_field: Option<u32>,
        path_len: usize,
        slot_start: usize,
        active: &mut [usize; MAX_SCHEMA_DEPTH],
        config: RowValidationConfig<'_>,
        workspace: &mut Workspace<POINTS>,
        build_output: bool,
    ) -> PyResult<(bool, Option<Py<PyAny>>)> {
        if let Some(plan) = config.schema.predicates()
            && let Some((is_row, capture)) = plan.capture(&workspace.path[..path_len])
        {
            match capture {
                Capture::Leaf {
                    slot,
                    leaf,
                    nullable,
                } => {
                    // A prepared Int64 range uses the same exact Python
                    // integer for the predicate operand and the field check.
                    if !COERCE
                        && !OUTPUT
                        && config.exact_rows.get(*leaf).is_none_or(Option::is_none)
                        && let RowRule::I64(lo, hi) = config.row_rules[*leaf]
                        && let Ok(integer) = value.cast_exact::<PyInt>()
                        && let Ok(integer) = integer.extract::<i64>()
                    {
                        #[cfg(test)]
                        crate::row_engine::count_python_operand();
                        let code = super::scalar::range_code(integer, lo, hi);
                        workspace.operands_mut(is_row)[*slot] =
                            Operand::scalar(code, ScalarValue::Signed(integer));
                        if let Some(code) = code {
                            workspace.record(root_field, code, path_len)?;
                        }
                        return Ok((code.is_none(), None));
                    }
                    let operand = if value.is_none() {
                        if *nullable {
                            Operand::Null
                        } else {
                            Operand::Unavailable
                        }
                    } else {
                        Self::operand::<COERCE, POINTS>(value, *leaf, config, &mut workspace.text)?
                    };
                    workspace.operands_mut(is_row)[*slot] = operand;
                }
                Capture::NullableStruct(slots) if value.is_none() => {
                    let operands = workspace.operands_mut(is_row);
                    for &slot in slots {
                        operands[slot] = Operand::Null;
                    }
                }
                Capture::NullableStruct(_) => {}
            }
        }
        self.scan_node::<COERCE, OUTPUT, POINTS>(
            node,
            value,
            root_field,
            path_len,
            slot_start,
            active,
            config,
            workspace,
            build_output,
        )
    }

    #[allow(clippy::too_many_arguments)]
    fn scan_node<const COERCE: bool, const OUTPUT: bool, const POINTS: usize>(
        &self,
        node: &Node,
        value: &Bound<'_, PyAny>,
        root_field: Option<u32>,
        path_len: usize,
        slot_start: usize,
        active: &mut [usize; MAX_SCHEMA_DEPTH],
        config: RowValidationConfig<'_>,
        workspace: &mut Workspace<POINTS>,
        build_output: bool,
    ) -> PyResult<(bool, Option<Py<PyAny>>)> {
        if let Node::Nullable {
            nullable, inner, ..
        } = node
        {
            if value.is_none() {
                if *nullable {
                    return Ok((true, None));
                }
                workspace.record(root_field, ErrorCode::NullNotAllowed, path_len)?;
                return Ok((false, None));
            }
            return self.scan_node::<COERCE, OUTPUT, POINTS>(
                inner,
                value,
                root_field,
                path_len,
                slot_start,
                active,
                config,
                workspace,
                build_output,
            );
        }
        match node {
            Node::Scalar { index, .. } => {
                let field = config
                    .schema
                    .field(*index)
                    .ok_or_else(|| internal_error("invalid compiled nested scalar index"))?;
                if let Some(Some(exact)) = config.exact_rows.get(*index) {
                    let rules = config
                        .schema
                        .exact_rules(*index)
                        .ok_or_else(|| internal_error("missing prepared exact rules"))?;
                    let (finding, replacement) =
                        super::check_or_convert::<COERCE>(exact, value, rules)?;
                    if let Some(finding) = finding {
                        workspace.record_finding(root_field, finding, path_len)?;
                        return Ok((false, None));
                    }
                    let replacement = if OUTPUT && build_output {
                        replacement
                            .map(|value_out| {
                                crate::rich_text::box_rich(value.py(), value_out).map(Bound::unbind)
                            })
                            .transpose()?
                    } else {
                        None
                    };
                    return Ok((true, replacement));
                }
                let rule = config.row_rules[*index];
                let (code, replacement) = if let Some(code) = rule.check_prepared::<COERCE>(value) {
                    (code, None)
                } else if matches!(rule, RowRule::Variable) {
                    (workspace.text.validate(value, field)?, None)
                } else {
                    rule.validate_fallback::<COERCE>(value, field.spec().primitive, || field)
                };
                if let Some(code) = code {
                    workspace.record(root_field, code, path_len)?;
                    return Ok((false, None));
                }
                let replacement = if OUTPUT && build_output {
                    replacement
                        .map(|scalar| box_scalar(value.py(), scalar))
                        .transpose()?
                } else {
                    None
                };
                Ok((true, replacement))
            }
            Node::List {
                minimum,
                maximum,
                item,
                ..
            } => {
                let Ok(list) = value.cast_exact::<PyList>() else {
                    workspace.record(root_field, ErrorCode::TypeMismatch, path_len)?;
                    return Ok((false, None));
                };
                enter_container(list.as_ptr() as usize, active, path_len)?;
                let len = list.len();
                let mut valid = true;
                if minimum.is_some_and(|limit| len < limit) {
                    workspace.record(root_field, ErrorCode::MinLength, path_len)?;
                    valid = false;
                } else if maximum.is_some_and(|limit| len > limit) {
                    workspace.record(root_field, ErrorCode::MaxLength, path_len)?;
                    valid = false;
                }
                let mut normalized: Option<Bound<'_, PyList>> = None;
                for (index, element) in list.iter().enumerate() {
                    workspace.descend(path_len, Segment::Index(index))?;
                    let (item_valid, replacement) = self.scan_node::<COERCE, OUTPUT, POINTS>(
                        item,
                        &element,
                        root_field,
                        path_len + 1,
                        slot_start,
                        active,
                        config,
                        workspace,
                        build_output && valid,
                    )?;
                    valid &= item_valid;
                    if !valid {
                        normalized = None;
                    } else if let Some(replacement) = replacement {
                        if normalized.is_none() {
                            let copy = PyList::empty(value.py());
                            for prior in 0..index {
                                copy.append(list.get_item(prior)?)?;
                            }
                            normalized = Some(copy);
                        }
                        normalized
                            .as_ref()
                            .ok_or_else(|| internal_error("normalized list was not staged"))?
                            .append(replacement.bind(value.py()))?;
                    } else if let Some(copy) = &normalized {
                        copy.append(&element)?;
                    }
                }
                leave_container(active, path_len);
                Ok((valid, normalized.map(|list| list.into_any().unbind())))
            }
            Node::Struct { .. } => {
                let Ok(dictionary) = value.cast_exact::<PyDict>() else {
                    workspace.record(root_field, ErrorCode::TypeMismatch, path_len)?;
                    return Ok((false, None));
                };
                self.scan_struct::<COERCE, OUTPUT, POINTS>(
                    node,
                    dictionary,
                    root_field,
                    path_len,
                    slot_start,
                    active,
                    config,
                    workspace,
                    build_output,
                )
            }
            Node::Nullable { .. } => Err(internal_error("invalid nested row nullability")),
        }
    }

    fn operand<const COERCE: bool, const POINTS: usize>(
        value: &Bound<'_, PyAny>,
        index: usize,
        config: RowValidationConfig<'_>,
        scratch: &mut UnicodeScratch<POINTS>,
    ) -> PyResult<RowOperand> {
        #[cfg(test)]
        crate::row_engine::count_python_operand();
        let field = config
            .schema
            .field(index)
            .ok_or_else(|| internal_error("unknown predicate leaf"))?;
        if let Some(exact) = config.schema.exact_rules(index) {
            if COERCE && let Ok(token) = value.cast_exact::<PyString>() {
                if token.as_any().len()? > 128 {
                    return Ok(Operand::Unavailable);
                }
                let parsed = token.to_str().ok().and_then(|text| {
                    licanius_core::text_conversion::parse_predicate(text, exact, true).ok()
                });
                return Ok(
                    parsed.map_or(Operand::Unavailable, |value| Operand::Exact(value.into()))
                );
            }
            let prepared = config.exact_rows[index]
                .as_ref()
                .ok_or_else(|| internal_error("missing exact predicate representation"))?;
            return Ok(prepared
                .predicate_value(value, exact)?
                .map_or(Operand::Unavailable, Operand::Exact));
        }
        let primitive = field.spec().primitive;
        if primitive.is_variable() {
            return Ok(
                if scratch
                    .validate(value, field)?
                    .is_some_and(representation_failure)
                {
                    Operand::Unavailable
                } else {
                    Operand::Text(value.clone().unbind())
                },
            );
        }
        let extracted = if COERCE && let Ok(string) = value.cast_exact::<PyString>() {
            super::scalar::parse_text_string(string, primitive)
        } else {
            super::scalar::extract_python_scalar(value, primitive, COERCE).map(|(value, _)| value)
        };
        Ok(extracted.map_or(Operand::Unavailable, |value| {
            crate::row_engine::scalar_operand(field, value)
        }))
    }

    fn report<const POINTS: usize>(
        &self,
        py: Python<'_>,
        workspace: &Workspace<POINTS>,
        schema: &CompiledSchema,
    ) -> PyResult<Py<PyTuple>> {
        let errors = render_nested_issues(py, self.0, &workspace.issues, schema.predicates())?;
        let summary = workspace
            .counts
            .as_ref()
            .map(|summary| {
                crate::reports::render_failure_summary(py, summary, |index| {
                    self.0.root_field_name(index)
                })
            })
            .transpose()?;
        ValidationWire {
            rows: workspace.rows_examined,
            count: workspace.error_count,
            managed: workspace.managed_bytes,
            requested: 1,
            effective: usize::from(workspace.rows_examined != 0),
            layout: crate::REPORT_LAYOUT,
            capacities: ReportCapacities {
                report: size_of::<Workspace<POINTS>>(),
                fields: workspace.slots.capacity() * size_of::<Option<DictEntry>>(),
                samples: workspace.issues.capacity() * size_of::<NestedIssue>()
                    + workspace.path.capacity() * size_of::<Segment>(),
                extra_samples: workspace.pending.capacity() * size_of::<PendingExtra>(),
                exact_arithmetic: licanius_core::exact::arithmetic_bytes(schema),
                text: workspace.text.bytes(),
                predicates: workspace.predicate_bytes,
                summary: workspace.counts.as_ref().map_or(0, |counts| counts.bytes()),
                ..Default::default()
            },
        }
        .pack(errors, &[], summary, None)
    }
}

fn path_slots(max_errors: usize) -> usize {
    if max_errors == 0 { 0 } else { PATH_CAPACITY }
}

fn operand_bytes(schema: &CompiledSchema, (row, item): (usize, usize)) -> Option<usize> {
    row.checked_add(item)?
        .checked_mul(size_of::<RowOperand>())?
        .checked_add(licanius_core::predicate::stack_bytes(schema))
}

impl<const POINTS: usize> Workspace<POINTS> {
    fn new(
        py: Python<'_>,
        schema: &NestedSchema,
        config: RowValidationConfig<'_>,
        plan: WorkspaceLayout,
    ) -> PyResult<Self> {
        let mut issues = Vec::new();
        let mut path = Vec::new();
        let mut pending = Vec::new();
        let mut slots = Vec::new();
        issues
            .try_reserve_exact(plan.sample_capacity)
            .map_err(|_| {
                pyo3::exceptions::PyMemoryError::new_err("could not reserve nested issue samples")
            })?;
        let path_len = plan.path_capacity;
        path.try_reserve_exact(path_len).map_err(|_| {
            pyo3::exceptions::PyMemoryError::new_err("could not reserve nested diagnostic path")
        })?;
        path.resize(path_len, Segment::Empty);
        pending
            .try_reserve_exact(plan.extra_capacity)
            .map_err(|_| {
                pyo3::exceptions::PyMemoryError::new_err("could not reserve nested pending issues")
            })?;
        slots.try_reserve_exact(plan.field_capacity).map_err(|_| {
            pyo3::exceptions::PyMemoryError::new_err("could not reserve nested field slots")
        })?;
        slots.resize_with(plan.field_capacity, || None);
        let counts = config
            .summarize
            .then(|| FailureCounts::try_new(schema.root_field_count(), true))
            .transpose()
            .map_err(|_| {
                pyo3::exceptions::PyMemoryError::new_err(
                    "could not reserve nested summary counters",
                )
            })?;
        let text = UnicodeScratch::<POINTS>::try_new(
            config.schema.max_pattern_states(),
            config.schema.max_staging_bytes(),
        )
        .map_err(|_| {
            pyo3::exceptions::PyMemoryError::new_err("could not reserve nested scalar text scratch")
        })?;
        let reserve_operands = |count| {
            let mut slots = Vec::new();
            slots
                .try_reserve_exact(count)
                .map_err(|_| memory_budget_error(py, plan.required_bytes, config.memory_budget))?;
            slots.resize_with(count, || Operand::Unavailable);
            Ok::<_, PyErr>(slots)
        };
        let row_operands = reserve_operands(plan.operand_slots.0)?;
        let item_operands = reserve_operands(plan.operand_slots.1)?;
        let predicate_bytes = operand_bytes(
            config.schema,
            (row_operands.capacity(), item_operands.capacity()),
        )
        .ok_or_else(|| schema_error("nested predicate workspace size overflow"))?;
        let mut workspace = Self {
            issues,
            path,
            pending,
            slots,
            row_operands,
            item_operands,
            predicate_bytes,
            counts,
            text,
            error_count: 0,
            rows_examined: 0,
            max_errors: config.max_errors,
            managed_bytes: 0,
            predicates: config.schema.predicates().is_some(),
        };
        workspace.managed_bytes = workspace
            .checked_bytes(plan.exact_arithmetic_bytes)
            .ok_or_else(|| schema_error("nested workspace size overflow"))?;
        if workspace.managed_bytes > config.memory_budget {
            return Err(memory_budget_error(
                py,
                workspace.managed_bytes.max(plan.required_bytes),
                config.memory_budget,
            ));
        }
        Ok(workspace)
    }

    fn checked_bytes(&self, exact_arithmetic_bytes: usize) -> Option<usize> {
        size_of::<Self>()
            .checked_add(
                self.issues
                    .capacity()
                    .checked_mul(size_of::<NestedIssue>())?,
            )?
            .checked_add(self.path.capacity().checked_mul(size_of::<Segment>())?)?
            .checked_add(
                self.pending
                    .capacity()
                    .checked_mul(size_of::<PendingExtra>())?,
            )?
            .checked_add(
                self.slots
                    .capacity()
                    .checked_mul(size_of::<Option<DictEntry>>())?,
            )?
            .checked_add(self.counts.as_ref().map_or(0, FailureCounts::bytes))?
            .checked_add(self.text.bytes())?
            .checked_add(exact_arithmetic_bytes)?
            .checked_add(self.predicate_bytes)
    }

    fn operands_mut(&mut self, is_row: bool) -> &mut [RowOperand] {
        if is_row {
            &mut self.row_operands
        } else {
            &mut self.item_operands
        }
    }

    fn clear_operands(&mut self, scope: &Scope, is_row: bool) {
        self.operands_mut(is_row)[..scope.references().len()].fill_with(|| Operand::Unavailable);
    }

    fn finish_predicates(
        &mut self,
        py: Python<'_>,
        scope: &Scope,
        field: Option<u32>,
        depth: usize,
        position: usize,
    ) -> PyResult<bool> {
        let is_row = depth == 0;
        let operands = self.operands_mut(is_row);
        let mut findings = [(0, ErrorCode::PredicateFailed); 128];
        let mut count = 0;
        scope.evaluate(
            |op, a, b| {
                operands[a]
                    .as_ref()
                    .compare(operands[b].as_ref(), op, |left, right| {
                        Ok::<_, PyErr>(if left.bind(py).eq(right.bind(py))? {
                            Ordering::Equal
                        } else {
                            Ordering::Less
                        })
                    })
            },
            |id, code| {
                findings[count] = (id, code);
                count += 1;
                Ok(())
            },
        )?;
        self.clear_operands(scope, is_row);
        for &(_, code) in &findings[..count] {
            self.count(field, code)?;
        }
        if count != 0 && position < self.max_errors {
            let template = self.issue(field, findings[0].1, depth);
            crate::reports::insert_scope_issues(
                &mut self.issues,
                position,
                self.max_errors,
                &template,
                &findings[..count],
            );
        }
        Ok(count == 0)
    }

    fn count(&mut self, field: Option<u32>, code: ErrorCode) -> PyResult<()> {
        self.error_count = self
            .error_count
            .checked_add(1)
            .ok_or_else(|| NativeCountOverflowError::new_err("validation error count overflow"))?;
        if let Some(summary) = &mut self.counts {
            summary
                .add(field.map(|index| index as usize), code, 1)
                .map_err(|error| NativeCountOverflowError::new_err(error.to_string()))?;
        }
        Ok(())
    }

    fn can_retain(&self) -> bool {
        self.issues.len() < self.max_errors
    }

    fn descend(&mut self, depth: usize, segment: Segment) -> PyResult<()> {
        if depth >= PATH_CAPACITY {
            return Err(NativeUnsupportedInputError::new_err(
                "nested path exceeds compiled depth limit",
            ));
        }
        if self.predicates || self.can_retain() {
            self.path[depth] = segment;
        }
        Ok(())
    }

    fn issue(&self, field_index: Option<u32>, code: ErrorCode, depth: usize) -> NestedIssue {
        let mut path = [Segment::Empty; PATH_CAPACITY];
        path[..depth].copy_from_slice(&self.path[..depth]);
        NestedIssue {
            row: self.rows_examined,
            field_index,
            code,
            path,
            path_len: depth as u8,
            extra_name: None,
            component: None,
            rule: None,
        }
    }

    fn record(&mut self, field: Option<u32>, code: ErrorCode, depth: usize) -> PyResult<()> {
        self.record_finding(field, code.into(), depth)
    }

    fn record_finding(
        &mut self,
        field: Option<u32>,
        finding: Finding,
        depth: usize,
    ) -> PyResult<()> {
        self.count(field, finding.code)?;
        if self.can_retain() {
            let mut issue = self.issue(field, finding.code, depth);
            issue.component = finding.component;
            self.issues.push(issue);
        }
        Ok(())
    }

    fn retain_extras(
        &mut self,
        start: usize,
        field: Option<u32>,
        depth: usize,
        py: Python<'_>,
    ) -> PyResult<()> {
        for index in start..self.pending.len() {
            if !self.can_retain() {
                break;
            }
            let issue = match &self.pending[index] {
                PendingExtra::Name(name) => {
                    let mut issue = self.issue(field, ErrorCode::ExtraField, depth);
                    let (name, lossy) = bounded_extra_name(name.bind(py))?;
                    issue.extra_name = Some(name);
                    // An extra name without a path segment marks an incomplete path.
                    // A lossy spelling could point to a different key in the input.
                    if !lossy && depth < PATH_CAPACITY {
                        issue.path[depth] = Segment::Extra;
                        issue.path_len += 1;
                    }
                    issue
                }
                PendingExtra::InvalidKey => self.issue(field, ErrorCode::InvalidKey, depth),
            };
            self.issues.push(issue);
        }
        self.pending.truncate(start);
        Ok(())
    }
}

fn enter_container(
    pointer: usize,
    active: &mut [usize; MAX_SCHEMA_DEPTH],
    depth: usize,
) -> PyResult<()> {
    if depth >= MAX_SCHEMA_DEPTH {
        return Err(NativeUnsupportedInputError::new_err(
            "nested input exceeds the compiled depth limit",
        ));
    }
    if active[..depth].contains(&pointer) {
        return Err(NativeUnsupportedInputError::new_err(
            "cyclic Python input containers are not supported",
        ));
    }
    active[depth] = pointer;
    Ok(())
}

fn leave_container(active: &mut [usize; MAX_SCHEMA_DEPTH], depth: usize) {
    active[depth] = 0;
}

fn box_scalar(py: Python<'_>, value: ScalarValue) -> PyResult<Py<PyAny>> {
    Ok(match value {
        ScalarValue::Unsigned(value) => value.into_pyobject(py)?.into_any().unbind(),
        ScalarValue::Signed(value) => value.into_pyobject(py)?.into_any().unbind(),
        ScalarValue::Float(value) => value.into_pyobject(py)?.into_any().unbind(),
        ScalarValue::Boolean(value) => pyo3::types::PyBool::new(py, value)
            .to_owned()
            .into_any()
            .unbind(),
    })
}

fn schema_error(message: impl std::fmt::Display) -> PyErr {
    pyo3::exceptions::PyValueError::new_err(message.to_string())
}
