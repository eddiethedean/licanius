//! Recursive fixed-schema Python row validation for Phase 0.7.

use std::collections::HashMap;
use std::mem::size_of;

use arrow_schema::{DataType as ArrowDataType, Field as ArrowField, Schema as ArrowSchema};
use licanius_core::{BoundedText, CompiledSchema, ErrorCode, ScalarValue, bounded_text};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDict, PyList, PyString, PyTuple};

use super::text::TextScratch;
use super::{RowInput, RowRule, RowValidationConfig, row_iterator};
use crate::errors::{
    InputLimit, NativeCountOverflowError, NativeUnsupportedInputError, memory_budget_error,
};

const MAX_SCHEMA_DEPTH: usize = 16;
const MAX_SCHEMA_NODES: usize = 4096;
const PATH_CAPACITY: usize = MAX_SCHEMA_DEPTH;

#[derive(Clone)]
pub(crate) enum Node {
    Struct {
        fields: Vec<Field>,
        lookup: HashMap<String, usize>,
    },
    List {
        minimum: Option<usize>,
        maximum: Option<usize>,
        item: Box<Node>,
    },
    Scalar(usize),
    Nullable {
        nullable: bool,
        inner: Box<Node>,
    },
}

#[derive(Clone)]
pub(crate) struct Field {
    pub(crate) name_id: u32,
    pub(crate) node: Node,
}

pub(crate) struct NestedSchema {
    root: Node,
    names: Vec<String>,
    max_active_slots: usize,
    root_fields: usize,
    arrow_schema: Option<std::sync::Arc<ArrowSchema>>,
}

impl NestedSchema {
    pub(crate) fn root(&self) -> &Node {
        &self.root
    }

    pub(crate) fn name(&self, id: u32) -> &str {
        &self.names[id as usize]
    }

    pub(crate) fn root_field_count(&self) -> usize {
        self.root_fields
    }

    pub(crate) fn arrow_schema(&self) -> std::sync::Arc<ArrowSchema> {
        std::sync::Arc::clone(
            self.arrow_schema
                .as_ref()
                .expect("compiled nested schema has an Arrow schema"),
        )
    }

    fn build_arrow_schema(&self, compiled: &CompiledSchema) -> std::sync::Arc<ArrowSchema> {
        let Node::Struct { fields, .. } = &self.root else {
            unreachable!("nested schema root is a struct")
        };
        let arrow_fields = fields
            .iter()
            .map(|field| self.arrow_field(self.name(field.name_id), &field.node, compiled))
            .collect::<Vec<_>>();
        std::sync::Arc::new(ArrowSchema::new(arrow_fields))
    }

    fn arrow_field(
        &self,
        name: &str,
        node: &Node,
        compiled: &CompiledSchema,
    ) -> std::sync::Arc<ArrowField> {
        let (inner, nullable) = match node {
            Node::Nullable { nullable, inner } => (inner.as_ref(), *nullable),
            _ => (node, false),
        };
        std::sync::Arc::new(ArrowField::new(
            name,
            self.arrow_type(inner, compiled),
            nullable,
        ))
    }

    fn arrow_type(&self, node: &Node, compiled: &CompiledSchema) -> ArrowDataType {
        match node {
            Node::Nullable { inner, .. } => self.arrow_type(inner, compiled),
            Node::Struct { fields, .. } => ArrowDataType::Struct(
                fields
                    .iter()
                    .map(|field| self.arrow_field(self.name(field.name_id), &field.node, compiled))
                    .collect::<Vec<_>>()
                    .into(),
            ),
            Node::List { item, .. } => {
                ArrowDataType::List(self.arrow_field("item", item, compiled))
            }
            Node::Scalar(index) => compiled.arrow_schema().field(*index).data_type().clone(),
        }
    }
}

#[derive(Clone, Copy, Default)]
enum Segment {
    #[default]
    Empty,
    Field(u32),
    Index(usize),
    Extra,
}

#[derive(Clone)]
struct NestedIssue {
    row: u64,
    field_index: Option<u32>,
    code: ErrorCode,
    path: [Segment; PATH_CAPACITY],
    path_len: u8,
    extra_name: Option<BoundedText<256>>,
}

struct PendingExtra(NestedIssue);
struct DictEntry {
    value: Py<PyAny>,
    replacement: Option<Py<PyAny>>,
}

struct Workspace {
    issues: Vec<NestedIssue>,
    pending: Vec<PendingExtra>,
    slots: Vec<Option<DictEntry>>,
    counts: Vec<u64>,
    text: TextScratch,
    error_count: u64,
    rows_examined: u64,
    max_errors: usize,
    root_fields: usize,
    summarize: bool,
    managed_bytes: usize,
}

impl NestedSchema {
    pub(crate) fn from_python(tree: &Bound<'_, PyAny>, schema: &CompiledSchema) -> PyResult<Self> {
        let mut names = Vec::new();
        let mut nodes = 0usize;
        let root = parse_node(tree, schema, &mut names, &mut nodes, 0)?;
        let (root_fields, max_active_slots) = match &root {
            Node::Struct { fields, .. } => (fields.len(), active_slots(&root)),
            _ => return Err(schema_error("nested schema root must be a struct")),
        };
        if nodes > MAX_SCHEMA_NODES {
            return Err(schema_error(format!(
                "nested schema exceeds the {MAX_SCHEMA_NODES}-node limit"
            )));
        }
        let mut nested = Self {
            root,
            names,
            max_active_slots,
            root_fields,
            arrow_schema: None,
        };
        nested.arrow_schema = Some(nested.build_arrow_schema(schema));
        Ok(nested)
    }

    pub(crate) fn validate_single(
        &self,
        row: &Bound<'_, PyAny>,
        schema: &CompiledSchema,
        config: RowValidationConfig<'_>,
        coerce: bool,
        output: bool,
    ) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
        self.run(
            RowInput::Single(row),
            schema,
            config,
            None,
            coerce,
            output,
            None,
        )
    }

    pub(crate) fn validate_rows(
        &self,
        rows: &Bound<'_, PyAny>,
        schema: &CompiledSchema,
        config: RowValidationConfig<'_>,
        max_rows: Option<usize>,
        coerce: bool,
        output: bool,
    ) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
        let output_source = if output {
            Some(
                rows.cast_exact::<PyList>()
                    .map_err(|_| {
                        NativeUnsupportedInputError::new_err("coerce_rows requires an exact list")
                    })?
                    .clone(),
            )
        } else {
            None
        };
        self.run(
            RowInput::Many { rows, max_rows },
            schema,
            config,
            max_rows,
            coerce,
            output,
            output_source,
        )
    }

    pub(crate) fn estimate_workspace(
        &self,
        compiled: &CompiledSchema,
        cap: usize,
        summarize: bool,
    ) -> PyResult<(usize, usize, usize, usize, usize, usize, usize)> {
        let report = size_of::<Workspace>();
        let samples = cap
            .checked_mul(size_of::<NestedIssue>())
            .ok_or_else(|| schema_error("nested workspace size overflow"))?;
        let extras = cap
            .checked_mul(MAX_SCHEMA_DEPTH)
            .and_then(|n| n.checked_mul(size_of::<PendingExtra>()))
            .ok_or_else(|| schema_error("nested workspace size overflow"))?;
        let field_slots = self
            .max_active_slots
            .checked_mul(size_of::<Option<DictEntry>>())
            .ok_or_else(|| schema_error("nested workspace size overflow"))?;
        let summary = if summarize {
            (self.root_fields + 1)
                .checked_mul(ErrorCode::COUNT)
                .and_then(|n| n.checked_mul(size_of::<u64>()))
                .ok_or_else(|| schema_error("nested summary size overflow"))?
        } else {
            0
        };
        let text = TextScratch::required_bytes(compiled)
            .ok_or_else(|| schema_error("nested text workspace size overflow"))?;
        let required = [report, samples, extras, field_slots, summary, text]
            .into_iter()
            .try_fold(0usize, usize::checked_add)
            .ok_or_else(|| schema_error("nested workspace size overflow"))?;
        Ok((
            required,
            report,
            field_slots,
            samples,
            extras,
            summary,
            text,
        ))
    }

    #[allow(clippy::too_many_arguments)]
    fn run<'py>(
        &self,
        input: RowInput<'_, 'py>,
        schema: &CompiledSchema,
        config: RowValidationConfig<'_>,
        max_rows: Option<usize>,
        coerce: bool,
        output: bool,
        output_source: Option<Bound<'py, PyList>>,
    ) -> PyResult<(Py<PyDict>, Option<Py<PyList>>)> {
        let (source, single) = match input {
            RowInput::Single(row) => (row, true),
            RowInput::Many { rows, .. } => (rows, false),
        };
        let py = source.py();
        if !single
            && (source.is_instance_of::<PyDict>()
                || source.is_instance_of::<PyString>()
                || source.is_instance_of::<pyo3::types::PyBytes>())
        {
            return Err(NativeUnsupportedInputError::new_err(
                "rows must be an iterable of exact dictionaries",
            ));
        }
        let source_list = if !single && source.is_exact_instance_of::<PyList>() {
            Some(source.cast::<PyList>()?)
        } else {
            None
        };
        if let (Some(list), Some(limit)) = (source_list, max_rows)
            && list.len() > limit
        {
            return Err(InputLimit::Rows.exceeded(py, limit));
        }
        let required = workspace_bytes(self, schema, config.max_errors, config.summarize)?;
        if required > config.memory_budget {
            return Err(memory_budget_error(py, required, config.memory_budget));
        }
        let mut workspace = Workspace::new(py, self, schema, config, required)?;
        let mut staged: Option<Bound<'py, PyList>> = None;
        let mut iterator = if single {
            None
        } else if source_list.is_some() {
            Some(source.try_iter()?)
        } else {
            Some(row_iterator(source)?)
        };
        let mut row_number = 0usize;
        loop {
            if row_number.is_multiple_of(1024) {
                py.check_signals()?;
            }
            let row = if single {
                if row_number != 0 {
                    break;
                }
                source.clone()
            } else {
                if max_rows.is_some_and(|limit| row_number >= limit) {
                    match iterator.as_mut().expect("iterator exists").next() {
                        None => break,
                        Some(Err(error)) => return Err(error),
                        Some(Ok(_)) => {
                            return Err(InputLimit::Rows.exceeded(py, max_rows.unwrap_or_default()));
                        }
                    }
                }
                match iterator.as_mut().expect("iterator exists").next() {
                    None => break,
                    Some(Err(error)) => return Err(error),
                    Some(Ok(row)) => row,
                }
            };
            workspace.slots.iter_mut().for_each(|slot| *slot = None);
            let mut active = [0usize; MAX_SCHEMA_DEPTH];
            let path = [Segment::Empty; PATH_CAPACITY];
            let mut normalized = None;
            let build_output = output && workspace.error_count == 0;
            if let Ok(dictionary) = row.cast_exact::<PyDict>() {
                let row_u64 = u64::try_from(row_number)
                    .map_err(|_| NativeCountOverflowError::new_err("row index overflow"))?;
                let (valid, replacement) = match (coerce, build_output) {
                    (true, true) => self.scan_struct::<true, true>(
                        &self.root,
                        dictionary,
                        row_u64,
                        None,
                        path,
                        0,
                        0,
                        &mut active,
                        schema,
                        config,
                        &mut workspace,
                        true,
                    )?,
                    (true, false) => self.scan_struct::<true, false>(
                        &self.root,
                        dictionary,
                        row_u64,
                        None,
                        path,
                        0,
                        0,
                        &mut active,
                        schema,
                        config,
                        &mut workspace,
                        false,
                    )?,
                    (false, true) => self.scan_struct::<false, true>(
                        &self.root,
                        dictionary,
                        row_u64,
                        None,
                        path,
                        0,
                        0,
                        &mut active,
                        schema,
                        config,
                        &mut workspace,
                        true,
                    )?,
                    (false, false) => self.scan_struct::<false, false>(
                        &self.root,
                        dictionary,
                        row_u64,
                        None,
                        path,
                        0,
                        0,
                        &mut active,
                        schema,
                        config,
                        &mut workspace,
                        false,
                    )?,
                };
                if valid {
                    normalized = replacement;
                }
            } else {
                let row_u64 = u64::try_from(row_number)
                    .map_err(|_| NativeCountOverflowError::new_err("row index overflow"))?;
                workspace.record(
                    NestedIssue {
                        row: row_u64,
                        field_index: None,
                        code: ErrorCode::InvalidRow,
                        path,
                        path_len: 0,
                        extra_name: None,
                    },
                    None,
                )?;
            }
            workspace.rows_examined = workspace
                .rows_examined
                .checked_add(1)
                .ok_or_else(|| NativeCountOverflowError::new_err("row count overflow"))?;
            if build_output && workspace.error_count == 0 {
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
                        .expect("created above")
                        .append(replacement.bind(py))?;
                } else if let Some(copy) = &staged {
                    copy.append(&row)?;
                }
            } else if workspace.error_count != 0 {
                staged = None;
            }
            row_number = row_number
                .checked_add(1)
                .ok_or_else(|| NativeCountOverflowError::new_err("row count overflow"))?;
        }
        let report = self.report(py, &workspace)?;
        let output_rows = if output && workspace.error_count == 0 {
            Some(staged.map_or_else(
                || output_source.expect("coerce_rows input list").unbind(),
                Bound::unbind,
            ))
        } else {
            None
        };
        Ok((report, output_rows))
    }

    #[allow(clippy::too_many_arguments)]
    fn scan_struct<const COERCE: bool, const OUTPUT: bool>(
        &self,
        node: &Node,
        value: &Bound<'_, PyDict>,
        row: u64,
        root_field: Option<u32>,
        mut path: [Segment; PATH_CAPACITY],
        path_len: usize,
        slot_start: usize,
        active: &mut [usize; MAX_SCHEMA_DEPTH],
        schema: &CompiledSchema,
        config: RowValidationConfig<'_>,
        workspace: &mut Workspace,
        build_output: bool,
    ) -> PyResult<(bool, Option<Py<PyAny>>)> {
        let Node::Struct { fields, lookup } = node else {
            unreachable!()
        };
        enter_container(value.as_ptr() as usize, active, path_len)?;
        for slot in workspace
            .slots
            .iter_mut()
            .skip(slot_start)
            .take(fields.len())
        {
            *slot = None;
        }
        let pending_start = workspace.pending.len();
        let mut pending_count = 0usize;
        let mut extra_count = 0usize;
        for (key, item) in value.iter() {
            let exact_string = key.cast_exact::<PyString>().ok();
            let text = exact_string
                .as_ref()
                .and_then(|s| s.to_str().ok().map(str::to_owned));
            let found = text.as_deref().and_then(|s| lookup.get(s).copied());
            if let Some(index) = found {
                let Some(slot) = workspace.slots.get_mut(slot_start + index) else {
                    return Err(memory_budget_error(
                        value.py(),
                        workspace.managed_bytes + size_of::<DictEntry>(),
                        config.memory_budget,
                    ));
                };
                *slot = Some(DictEntry {
                    value: item.clone().unbind(),
                    replacement: None,
                });
            } else {
                let code = if key.is_exact_instance_of::<PyString>() {
                    ErrorCode::ExtraField
                } else {
                    ErrorCode::InvalidKey
                };
                workspace.count(root_field, code)?;
                if pending_count < workspace.max_errors {
                    let mut extra_path = path;
                    let mut extra_len = path_len;
                    let name = if code == ErrorCode::ExtraField {
                        exact_string.as_ref().map(|s| {
                            let display = text
                                .as_deref()
                                .map(str::to_owned)
                                .unwrap_or_else(|| s.to_string_lossy().into_owned());
                            BoundedText::new(&display)
                        })
                    } else {
                        None
                    };
                    if let Some(name) = name.as_ref() {
                        if extra_len < PATH_CAPACITY {
                            extra_path[extra_len] = Segment::Extra;
                            extra_len += 1;
                        }
                        let issue = NestedIssue {
                            row,
                            field_index: root_field,
                            code,
                            path: extra_path,
                            path_len: extra_len as u8,
                            extra_name: Some(name.clone()),
                        };
                        workspace.pending.push(PendingExtra(issue));
                    } else if code == ErrorCode::InvalidKey {
                        workspace.pending.push(PendingExtra(NestedIssue {
                            row,
                            field_index: root_field,
                            code,
                            path,
                            path_len: path_len as u8,
                            extra_name: None,
                        }));
                    }
                    pending_count += 1;
                }
                extra_count = extra_count.saturating_add(1);
            }
        }
        let mut valid = extra_count == 0;
        let mut any_changed = false;
        for (index, field) in fields.iter().enumerate() {
            if path_len >= PATH_CAPACITY {
                return Err(NativeUnsupportedInputError::new_err(
                    "nested path exceeds compiled depth limit",
                ));
            }
            path[path_len] = Segment::Field(field.name_id);
            let child_root = if root_field.is_none() {
                Some(index as u32)
            } else {
                root_field
            };
            let slot_index = slot_start + index;
            let Some(entry) = workspace.slots[slot_index].as_ref() else {
                workspace.record(
                    NestedIssue {
                        row,
                        field_index: child_root,
                        code: ErrorCode::MissingField,
                        path,
                        path_len: (path_len + 1) as u8,
                        extra_name: None,
                    },
                    child_root,
                )?;
                valid = false;
                continue;
            };
            let child_value = entry.value.clone_ref(value.py());
            let (child_valid, replacement) = self.scan_node::<COERCE, OUTPUT>(
                &field.node,
                child_value.bind(value.py()),
                row,
                child_root,
                path,
                path_len + 1,
                slot_start + fields.len(),
                active,
                schema,
                config,
                workspace,
                build_output,
            )?;
            valid &= child_valid;
            if let Some(replacement) = replacement {
                workspace.slots[slot_index]
                    .as_mut()
                    .expect("field slot exists")
                    .replacement = Some(replacement);
                any_changed = true;
            }
        }
        let pending_end = workspace.pending.len();
        for index in pending_start..pending_end {
            let issue = workspace.pending[index].0.clone();
            workspace.retain(issue);
        }
        workspace.pending.truncate(pending_start);
        leave_container(active, path_len);
        if !valid || !build_output || !any_changed {
            return Ok((valid, None));
        }
        let rebuilt = PyDict::new(value.py());
        for (key, item) in value.iter() {
            let replacement = key
                .cast_exact::<PyString>()
                .ok()
                .and_then(|s| s.to_str().ok())
                .and_then(|s| lookup.get(s).copied())
                .and_then(|index| {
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

    #[allow(clippy::too_many_arguments)]
    fn scan_node<const COERCE: bool, const OUTPUT: bool>(
        &self,
        node: &Node,
        value: &Bound<'_, PyAny>,
        row: u64,
        root_field: Option<u32>,
        path: [Segment; PATH_CAPACITY],
        path_len: usize,
        slot_start: usize,
        active: &mut [usize; MAX_SCHEMA_DEPTH],
        schema: &CompiledSchema,
        config: RowValidationConfig<'_>,
        workspace: &mut Workspace,
        build_output: bool,
    ) -> PyResult<(bool, Option<Py<PyAny>>)> {
        if let Node::Nullable { nullable, inner } = node {
            if value.is_none() {
                if *nullable {
                    return Ok((true, None));
                }
                workspace.record(
                    NestedIssue {
                        row,
                        field_index: root_field,
                        code: ErrorCode::NullNotAllowed,
                        path,
                        path_len: path_len as u8,
                        extra_name: None,
                    },
                    root_field,
                )?;
                return Ok((false, None));
            }
            return self.scan_node::<COERCE, OUTPUT>(
                inner,
                value,
                row,
                root_field,
                path,
                path_len,
                slot_start,
                active,
                schema,
                config,
                workspace,
                build_output,
            );
        }
        match node {
            Node::Scalar(index) => {
                let field = schema.field(*index).expect("compiled scalar leaf");
                let rule = config.row_rules[*index];
                let (code, replacement) = if let Some(code) = rule.check_prepared::<COERCE>(value) {
                    (code, None)
                } else if matches!(rule, RowRule::Variable) {
                    (workspace.text.validate(value, field)?, None)
                } else {
                    rule.validate_fallback::<COERCE>(value, field.spec().primitive, || field)
                };
                if let Some(code) = code {
                    workspace.record(
                        NestedIssue {
                            row,
                            field_index: root_field,
                            code,
                            path,
                            path_len: path_len as u8,
                            extra_name: None,
                        },
                        root_field,
                    )?;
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
            } => {
                let Ok(list) = value.cast_exact::<PyList>() else {
                    workspace.record(
                        NestedIssue {
                            row,
                            field_index: root_field,
                            code: ErrorCode::TypeMismatch,
                            path,
                            path_len: path_len as u8,
                            extra_name: None,
                        },
                        root_field,
                    )?;
                    return Ok((false, None));
                };
                enter_container(list.as_ptr() as usize, active, path_len)?;
                let len = list.len();
                let mut valid = true;
                if minimum.is_some_and(|limit| len < limit) {
                    workspace.record(
                        NestedIssue {
                            row,
                            field_index: root_field,
                            code: ErrorCode::MinLength,
                            path,
                            path_len: path_len as u8,
                            extra_name: None,
                        },
                        root_field,
                    )?;
                    valid = false;
                } else if maximum.is_some_and(|limit| len > limit) {
                    workspace.record(
                        NestedIssue {
                            row,
                            field_index: root_field,
                            code: ErrorCode::MaxLength,
                            path,
                            path_len: path_len as u8,
                            extra_name: None,
                        },
                        root_field,
                    )?;
                    valid = false;
                }
                let mut normalized: Option<Bound<'_, PyList>> = None;
                for (index, element) in list.iter().enumerate() {
                    if path_len >= PATH_CAPACITY {
                        return Err(NativeUnsupportedInputError::new_err(
                            "nested path exceeds compiled depth limit",
                        ));
                    }
                    let mut item_path = path;
                    item_path[path_len] = Segment::Index(index);
                    let (item_valid, replacement) = self.scan_node::<COERCE, OUTPUT>(
                        item,
                        &element,
                        row,
                        root_field,
                        item_path,
                        path_len + 1,
                        slot_start,
                        active,
                        schema,
                        config,
                        workspace,
                        build_output,
                    )?;
                    valid &= item_valid;
                    if let Some(replacement) = replacement {
                        if normalized.is_none() {
                            let copy = PyList::empty(value.py());
                            for prior in 0..index {
                                copy.append(list.get_item(prior)?)?;
                            }
                            normalized = Some(copy);
                        }
                        normalized
                            .as_ref()
                            .expect("created above")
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
                    workspace.record(
                        NestedIssue {
                            row,
                            field_index: root_field,
                            code: ErrorCode::TypeMismatch,
                            path,
                            path_len: path_len as u8,
                            extra_name: None,
                        },
                        root_field,
                    )?;
                    return Ok((false, None));
                };
                self.scan_struct::<COERCE, OUTPUT>(
                    node,
                    dictionary,
                    row,
                    root_field,
                    path,
                    path_len,
                    slot_start,
                    active,
                    schema,
                    config,
                    workspace,
                    build_output,
                )
            }
            Node::Nullable { .. } => unreachable!(),
        }
    }

    fn report(&self, py: Python<'_>, workspace: &Workspace) -> PyResult<Py<PyDict>> {
        let report = PyDict::new(py);
        report.set_item("rows_examined", workspace.rows_examined)?;
        report.set_item("error_count", workspace.error_count)?;
        report.set_item("valid", workspace.error_count == 0)?;
        report.set_item(
            "truncated",
            workspace.error_count > workspace.issues.len() as u64,
        )?;
        report.set_item("managed_bytes", workspace.managed_bytes)?;
        report.set_item("report_bytes", size_of::<Workspace>())?;
        report.set_item(
            "field_view_bytes",
            workspace.slots.capacity() * size_of::<Option<DictEntry>>(),
        )?;
        report.set_item(
            "sample_bytes",
            workspace.issues.capacity() * size_of::<NestedIssue>(),
        )?;
        report.set_item(
            "extra_sample_bytes",
            workspace.pending.capacity() * size_of::<PendingExtra>(),
        )?;
        report.set_item("conversion_bytes", 0)?;
        report.set_item("schema_bytes", 0)?;
        report.set_item("text_scratch_bytes", workspace.text.bytes())?;
        report.set_item("row_mode", true)?;
        report.set_item(
            "effective_workers",
            usize::from(workspace.rows_examined != 0),
        )?;
        let errors = PyList::empty(py);
        for issue in &workspace.issues {
            let field = issue
                .field_index
                .map(|i| BoundedText::<256>::new(self.root_field_name(i as usize)));
            let (path, path_truncated) = self.render_path(py, issue)?;
            errors.append((
                issue.row,
                issue.field_index,
                field.as_ref().map(BoundedText::as_str),
                issue.code.as_str(),
                path,
                path_truncated,
            ))?;
        }
        report.set_item("errors", errors)?;
        if workspace.summarize {
            let summary = PyList::empty(py);
            let code_count = ErrorCode::COUNT;
            for field in 0..=self.root_fields {
                for code_index in 0..code_count {
                    let count = workspace.counts[field * code_count + code_index];
                    if count == 0 {
                        continue;
                    }
                    let code = error_from_index(code_index + 1).expect("code index is valid");
                    let index = if field == self.root_fields {
                        None
                    } else {
                        Some(field as u32)
                    };
                    let name =
                        index.map(|i| BoundedText::<256>::new(self.root_field_name(i as usize)));
                    summary.append((
                        index,
                        name.as_ref().map(BoundedText::as_str),
                        code.as_str(),
                        count,
                    ))?;
                }
            }
            report.set_item("failure_summary", summary)?;
            report.set_item(
                "summary_bytes",
                workspace.counts.capacity() * size_of::<u64>(),
            )?;
        }
        Ok(report.into())
    }

    fn root_field_name(&self, index: usize) -> &str {
        match &self.root {
            Node::Struct { fields, .. } => &self.names[fields[index].name_id as usize],
            _ => unreachable!(),
        }
    }

    fn render_path<'py>(
        &self,
        py: Python<'py>,
        issue: &NestedIssue,
    ) -> PyResult<(Bound<'py, PyTuple>, bool)> {
        let mut values = Vec::<Py<PyAny>>::new();
        values
            .try_reserve_exact(issue.path_len as usize)
            .map_err(|_| {
                pyo3::exceptions::PyMemoryError::new_err("could not reserve error path")
            })?;
        let mut rendered_bytes = 0usize;
        let mut was_truncated = false;
        for segment in issue.path.iter().take(issue.path_len as usize) {
            match segment {
                Segment::Field(index) => {
                    let remaining = 256usize.saturating_sub(rendered_bytes);
                    let value = bounded_text(&self.names[*index as usize], remaining);
                    was_truncated |= value.len() < self.names[*index as usize].len();
                    rendered_bytes = rendered_bytes.saturating_add(value.len());
                    values.push(PyString::new(py, &value).into_any().unbind());
                }
                Segment::Index(index) => {
                    let value = index.to_string();
                    rendered_bytes = rendered_bytes.saturating_add(value.len());
                    was_truncated |= rendered_bytes > 256;
                    values.push(index.into_pyobject(py)?.into_any().unbind());
                }
                Segment::Extra => {
                    let value = issue
                        .extra_name
                        .as_ref()
                        .map(BoundedText::as_str)
                        .unwrap_or("");
                    let remaining = 256usize.saturating_sub(rendered_bytes);
                    let value = bounded_text(value, remaining);
                    rendered_bytes = rendered_bytes.saturating_add(value.len());
                    was_truncated |= value.ends_with('…');
                    values.push(PyString::new(py, &value).into_any().unbind());
                }
                Segment::Empty => unreachable!(),
            }
        }
        Ok((
            PyTuple::new(py, values.iter().map(|item| item.bind(py)))?,
            was_truncated,
        ))
    }
}

fn workspace_bytes(
    schema: &NestedSchema,
    compiled: &CompiledSchema,
    cap: usize,
    summarize: bool,
) -> PyResult<usize> {
    Ok(schema.estimate_workspace(compiled, cap, summarize)?.0)
}

impl Workspace {
    fn new(
        py: Python<'_>,
        schema: &NestedSchema,
        compiled: &CompiledSchema,
        config: RowValidationConfig<'_>,
        requested: usize,
    ) -> PyResult<Self> {
        let pending_capacity = config
            .max_errors
            .checked_mul(MAX_SCHEMA_DEPTH)
            .ok_or_else(|| schema_error("nested workspace size overflow"))?;
        let mut issues = Vec::new();
        let mut pending = Vec::new();
        let mut slots = Vec::new();
        let mut counts = Vec::new();
        issues.try_reserve_exact(config.max_errors).map_err(|_| {
            pyo3::exceptions::PyMemoryError::new_err("could not reserve nested issue samples")
        })?;
        pending.try_reserve_exact(pending_capacity).map_err(|_| {
            pyo3::exceptions::PyMemoryError::new_err("could not reserve nested pending issues")
        })?;
        slots
            .try_reserve_exact(schema.max_active_slots)
            .map_err(|_| {
                pyo3::exceptions::PyMemoryError::new_err("could not reserve nested field slots")
            })?;
        slots.resize_with(schema.max_active_slots, || None);
        if config.summarize {
            let count = (schema.root_fields + 1)
                .checked_mul(ErrorCode::COUNT)
                .ok_or_else(|| schema_error("nested summary size overflow"))?;
            counts.try_reserve_exact(count).map_err(|_| {
                pyo3::exceptions::PyMemoryError::new_err(
                    "could not reserve nested summary counters",
                )
            })?;
            counts.resize(count, 0);
        }
        let text = TextScratch::try_new(compiled).map_err(|_| {
            pyo3::exceptions::PyMemoryError::new_err("could not reserve nested scalar text scratch")
        })?;
        let mut workspace = Self {
            issues,
            pending,
            slots,
            counts,
            text,
            error_count: 0,
            rows_examined: 0,
            max_errors: config.max_errors,
            root_fields: schema.root_fields,
            summarize: config.summarize,
            managed_bytes: 0,
        };
        workspace.managed_bytes = workspace
            .checked_bytes()
            .ok_or_else(|| schema_error("nested workspace size overflow"))?;
        if workspace.managed_bytes > config.memory_budget {
            return Err(memory_budget_error(
                py,
                workspace.managed_bytes.max(requested),
                config.memory_budget,
            ));
        }
        Ok(workspace)
    }

    fn checked_bytes(&self) -> Option<usize> {
        size_of::<Self>()
            .checked_add(
                self.issues
                    .capacity()
                    .checked_mul(size_of::<NestedIssue>())?,
            )?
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
            .checked_add(self.counts.capacity().checked_mul(size_of::<u64>())?)?
            .checked_add(self.text.bytes())
    }

    fn count(&mut self, field: Option<u32>, code: ErrorCode) -> PyResult<()> {
        self.error_count = self
            .error_count
            .checked_add(1)
            .ok_or_else(|| NativeCountOverflowError::new_err("validation error count overflow"))?;
        if self.summarize {
            let group = field.map_or(self.root_fields, |index| index as usize);
            let slot = group
                .checked_mul(ErrorCode::COUNT)
                .and_then(|v| v.checked_add(code as usize - 1))
                .ok_or_else(|| {
                    NativeCountOverflowError::new_err("failure summary index overflow")
                })?;
            self.counts[slot] = self.counts[slot].checked_add(1).ok_or_else(|| {
                NativeCountOverflowError::new_err("failure summary count overflow")
            })?;
        }
        Ok(())
    }

    fn record(&mut self, issue: NestedIssue, group: Option<u32>) -> PyResult<()> {
        self.count(group, issue.code)?;
        self.retain(issue);
        Ok(())
    }

    fn retain(&mut self, issue: NestedIssue) {
        if self.issues.len() < self.max_errors {
            self.issues.push(issue);
        }
    }
}

fn parse_node(
    value: &Bound<'_, PyAny>,
    schema: &CompiledSchema,
    names: &mut Vec<String>,
    nodes: &mut usize,
    depth: usize,
) -> PyResult<Node> {
    let tuple = value
        .cast_exact::<PyTuple>()
        .map_err(|_| schema_error("malformed nested schema node"))?;
    let tag = tuple.get_item(0)?.extract::<String>()?;
    if tag != "nullable" {
        *nodes = nodes
            .checked_add(1)
            .ok_or_else(|| schema_error("nested schema node count overflow"))?;
        if *nodes > MAX_SCHEMA_NODES {
            return Err(schema_error(format!(
                "nested schema exceeds the {MAX_SCHEMA_NODES}-node limit"
            )));
        }
    }
    match tag.as_str() {
        "nullable" if tuple.len() == 3 => {
            let nullable = tuple.get_item(1)?.extract::<bool>()?;
            let inner = parse_node(&tuple.get_item(2)?, schema, names, nodes, depth)?;
            Ok(Node::Nullable {
                nullable,
                inner: Box::new(inner),
            })
        }
        "struct" if tuple.len() == 2 => {
            let level = depth
                .checked_add(1)
                .ok_or_else(|| schema_error("nested schema depth overflow"))?;
            check_depth(level)?;
            let declarations = tuple.get_item(1)?.cast_into::<PyTuple>()?;
            let mut fields = Vec::new();
            let mut lookup = HashMap::new();
            fields.try_reserve_exact(declarations.len()).map_err(|_| {
                pyo3::exceptions::PyMemoryError::new_err("could not reserve nested fields")
            })?;
            lookup.try_reserve(declarations.len()).map_err(|_| {
                pyo3::exceptions::PyMemoryError::new_err("could not reserve nested field lookup")
            })?;
            for declaration in declarations.iter() {
                let pair = declaration
                    .cast_exact::<PyTuple>()
                    .map_err(|_| schema_error("malformed nested field declaration"))?;
                if pair.len() != 2 {
                    return Err(schema_error("malformed nested field declaration"));
                }
                let py_name_value = pair.get_item(0)?;
                let py_name = py_name_value
                    .cast_exact::<PyString>()
                    .map_err(|_| schema_error("nested field names must be exact strings"))?;
                let name = py_name
                    .to_str()
                    .map_err(|_| schema_error("nested field names must be valid UTF-8"))?
                    .to_owned();
                if name.is_empty() || lookup.contains_key(&name) {
                    return Err(schema_error(
                        "nested field names must be nonempty and unique",
                    ));
                }
                let name_id = u32::try_from(names.len())
                    .map_err(|_| schema_error("nested field name table exceeds u32"))?;
                names.try_reserve(1).map_err(|_| {
                    pyo3::exceptions::PyMemoryError::new_err("could not reserve nested field names")
                })?;
                names.push(name.clone());
                let child = parse_node(&pair.get_item(1)?, schema, names, nodes, level)?;
                lookup.insert(name.clone(), fields.len());
                fields.push(Field {
                    name_id,
                    node: child,
                });
            }
            if fields.is_empty() {
                return Err(schema_error(
                    "nested structs must declare at least one field",
                ));
            }
            Ok(Node::Struct { fields, lookup })
        }
        "list" if tuple.len() == 4 => {
            let level = depth
                .checked_add(1)
                .ok_or_else(|| schema_error("nested schema depth overflow"))?;
            check_depth(level)?;
            let minimum = optional_usize(&tuple.get_item(1)?)?;
            let maximum = optional_usize(&tuple.get_item(2)?)?;
            if minimum.zip(maximum).is_some_and(|(min, max)| min > max) {
                return Err(schema_error("list length bounds are contradictory"));
            }
            let item = parse_node(&tuple.get_item(3)?, schema, names, nodes, level)?;
            Ok(Node::List {
                minimum,
                maximum,
                item: Box::new(item),
            })
        }
        "scalar" if tuple.len() == 2 => {
            let index = tuple.get_item(1)?.extract::<usize>()?;
            if index >= schema.fields().len() {
                return Err(schema_error(
                    "nested scalar references an unknown compiled field",
                ));
            }
            Ok(Node::Scalar(index))
        }
        _ => Err(schema_error("unknown or malformed nested schema node")),
    }
}

fn check_depth(depth: usize) -> PyResult<()> {
    if depth > MAX_SCHEMA_DEPTH {
        Err(schema_error(format!(
            "nested schema exceeds the {MAX_SCHEMA_DEPTH}-level depth limit"
        )))
    } else {
        Ok(())
    }
}

fn optional_usize(value: &Bound<'_, PyAny>) -> PyResult<Option<usize>> {
    if value.is_none() {
        Ok(None)
    } else {
        value.extract::<usize>().map(Some)
    }
}

fn active_slots(node: &Node) -> usize {
    match node {
        Node::Struct { fields, .. } => fields.len().saturating_add(
            fields
                .iter()
                .map(|field| active_slots(&field.node))
                .max()
                .unwrap_or(0),
        ),
        Node::List { item, .. } | Node::Nullable { inner: item, .. } => active_slots(item),
        Node::Scalar(_) => 0,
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

fn error_from_index(value: usize) -> Option<ErrorCode> {
    Some(match value {
        1 => ErrorCode::NullNotAllowed,
        2 => ErrorCode::NonFinite,
        3 => ErrorCode::LowerBound,
        4 => ErrorCode::UpperBound,
        5 => ErrorCode::NotEqual,
        6 => ErrorCode::ForbiddenValue,
        7 => ErrorCode::NotMultipleOf,
        8 => ErrorCode::TypeMismatch,
        9 => ErrorCode::OutOfRange,
        10 => ErrorCode::InvalidToken,
        11 => ErrorCode::PrecisionLoss,
        12 => ErrorCode::MissingField,
        13 => ErrorCode::InvalidRow,
        14 => ErrorCode::ExtraField,
        15 => ErrorCode::InvalidKey,
        16 => ErrorCode::InvalidUnicode,
        17 => ErrorCode::MinLength,
        18 => ErrorCode::MaxLength,
        19 => ErrorCode::MinByteLength,
        20 => ErrorCode::MaxByteLength,
        21 => ErrorCode::Blank,
        22 => ErrorCode::PrefixMismatch,
        23 => ErrorCode::SuffixMismatch,
        24 => ErrorCode::SubstringMissing,
        25 => ErrorCode::NotInSet,
        26 => ErrorCode::PatternInputTooLong,
        27 => ErrorCode::PatternMismatch,
        28 => ErrorCode::InvalidEmail,
        29 => ErrorCode::InvalidUrl,
        30 => ErrorCode::InvalidUuid,
        _ => return None,
    })
}

fn schema_error(message: impl std::fmt::Display) -> PyErr {
    pyo3::exceptions::PyValueError::new_err(message.to_string())
}
