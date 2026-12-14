//! Recursive fixed-schema Python row validation for Phase 0.7.

use std::collections::{HashMap, HashSet};
use std::mem::size_of;
use std::sync::Arc;

use arrow_schema::{DataType as ArrowDataType, Field as ArrowField, Schema as ArrowSchema};
use licanius_core::{BoundedText, CompiledSchema, ErrorCode, ScalarValue};
use pyo3::prelude::*;
use pyo3::types::{PyAny, PyDict, PyList, PyString, PyTuple};

use super::text::TextScratch;
use super::workspace::bounded_extra_name;
use super::{RowInput, RowRule, RowValidationConfig, lookup_key, row_iterator};
use crate::diagnostic_path::{CapturedName, Segment, path_to_tuple};
use crate::errors::{
    InputLimit, NativeCountOverflowError, NativeUnsupportedInputError, memory_budget_error,
};

const MAX_SCHEMA_DEPTH: usize = 16;
const MAX_SCHEMA_NODES: usize = 4096;
const MAX_DESCRIPTOR_DEPTH: usize = MAX_SCHEMA_DEPTH * 2 + 1;
const PATH_CAPACITY: usize = MAX_SCHEMA_DEPTH;

#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum JsonTextRule {
    General,
    Unconstrained,
    NonEmpty,
}

#[derive(Clone)]
pub(crate) enum Node {
    Struct {
        fields: Vec<Field>,
        lookup: HashMap<String, usize>,
        max_key_chars: usize,
    },
    List {
        minimum: Option<usize>,
        maximum: Option<usize>,
        item: Arc<Node>,
    },
    Scalar {
        index: usize,
        json_text_rule: JsonTextRule,
    },
    Nullable {
        nullable: bool,
        inner: Arc<Node>,
    },
}

#[derive(Clone, Copy)]
pub(crate) struct JsonFieldPrefix {
    pub(crate) token: [u8; 16],
    pub(crate) width: u8,
    pub(crate) mask: [u8; 16],
    pub(crate) kind: JsonPrefixValue,
}

#[derive(Clone, Copy)]
pub(crate) enum JsonPrefixValue {
    Object,
    Text { index: usize, nonempty: bool },
    Number { index: usize },
}

impl JsonFieldPrefix {
    fn compile(name: &str, node: &Node) -> Option<Self> {
        // Two quotes, the colon and the first byte of the value require four bytes.
        if name.len() > 12 {
            return None;
        }
        let Node::Nullable { inner, .. } = node else {
            return None;
        };
        let (kind, opener) = match inner.as_ref() {
            Node::Scalar {
                index,
                json_text_rule,
            } if *json_text_rule != JsonTextRule::General => (
                JsonPrefixValue::Text {
                    index: *index,
                    nonempty: *json_text_rule == JsonTextRule::NonEmpty,
                },
                b'"',
            ),
            Node::Scalar { index, .. } => (JsonPrefixValue::Number { index: *index }, 0),
            Node::Struct { .. } => (JsonPrefixValue::Object, b'{'),
            _ => return None,
        };
        let width = name.len() + 4;
        let mut token = [0; 16];
        token[0] = b'"';
        token[1..1 + name.len()].copy_from_slice(name.as_bytes());
        token[1 + name.len()..width - 1].copy_from_slice(b"\":");
        token[width - 1] = opener;
        let mut mask = [0; 16];
        if matches!(kind, JsonPrefixValue::Number { .. }) {
            // Match the number starter separately.
            mask[..width - 1].fill(255);
        } else {
            mask[..width].fill(255);
        }
        Some(Self {
            token,
            width: width as u8,
            mask,
            kind,
        })
    }
}

#[derive(Clone)]
pub(crate) struct Field {
    pub(crate) name_id: u32,
    pub(crate) unescaped_json_name: bool,
    pub(crate) node: Arc<Node>,
}

pub(crate) struct NestedSchema {
    json_prefixes: Vec<Option<JsonFieldPrefix>>,
    root: Arc<Node>,
    names: Vec<String>,
    python_names: Vec<Py<PyString>>,
    max_active_slots: usize,
    root_fields: usize,
    arrow_schema: Arc<ArrowSchema>,
}

impl NestedSchema {
    pub(crate) fn root(&self) -> &Node {
        &self.root
    }

    pub(crate) fn name(&self, id: u32) -> &str {
        &self.names[id as usize]
    }

    pub(crate) fn json_prefix(&self, id: u32) -> Option<&JsonFieldPrefix> {
        self.json_prefixes[id as usize].as_ref()
    }

    pub(crate) fn python_name(&self, id: u32) -> &Py<PyString> {
        &self.python_names[id as usize]
    }

    pub(crate) fn root_field_count(&self) -> usize {
        self.root_fields
    }

    pub(crate) fn max_active_slots(&self) -> usize {
        self.max_active_slots
    }

    pub(crate) fn arrow_schema(&self) -> Arc<ArrowSchema> {
        Arc::clone(&self.arrow_schema)
    }

    pub(crate) fn root_field_index(&self, name: &str) -> Option<usize> {
        match self.root.as_ref() {
            Node::Struct { lookup, .. } => lookup.get(name).copied(),
            _ => None,
        }
    }
}

struct ArrowDefinitions<'a> {
    names: &'a [String],
    compiled: &'a CompiledSchema,
    types: HashMap<usize, ArrowDataType>,
}

impl ArrowDefinitions<'_> {
    fn field(&mut self, name: &str, node: &Arc<Node>) -> Arc<ArrowField> {
        let (inner, nullable) = match node.as_ref() {
            Node::Nullable { nullable, inner } => (inner, *nullable),
            _ => (node, false),
        };
        Arc::new(ArrowField::new(name, self.data_type(inner), nullable))
    }

    fn data_type(&mut self, node: &Arc<Node>) -> ArrowDataType {
        let address = Arc::as_ptr(node).addr();
        if let Some(data_type) = self.types.get(&address) {
            return data_type.clone();
        }
        let data_type = match node.as_ref() {
            Node::Nullable { inner, .. } => self.data_type(inner),
            Node::Struct { fields, .. } => ArrowDataType::Struct(
                fields
                    .iter()
                    .map(|field| self.field(&self.names[field.name_id as usize], &field.node))
                    .collect::<Vec<_>>()
                    .into(),
            ),
            Node::List { item, .. } => ArrowDataType::List(self.field("item", item)),
            Node::Scalar { index, .. } => self
                .compiled
                .arrow_schema()
                .field(*index)
                .data_type()
                .clone(),
        };
        self.types.insert(address, data_type.clone());
        data_type
    }
}

struct NestedIssue {
    row: u64,
    field_index: Option<u32>,
    code: ErrorCode,
    path: [Segment; PATH_CAPACITY],
    path_len: u8,
    extra_name: Option<CapturedName>,
}

enum PendingExtra {
    Name(Py<PyString>),
    InvalidKey,
}

struct DictEntry {
    value: Py<PyAny>,
    replacement: Option<Py<PyAny>>,
}

struct Workspace {
    issues: Vec<NestedIssue>,
    path: Vec<Segment>,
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
        let mut parser = DescriptorParser {
            schema,
            names: Vec::new(),
            json_prefixes: Vec::new(),
            nodes: 0,
            active: HashSet::new(),
            definitions: HashMap::new(),
        };
        let root = parser.parse(tree, 0, 1, false)?;
        let Node::Struct { fields, .. } = root.as_ref() else {
            return Err(schema_error("nested schema root must be a struct"));
        };
        let (depth, max_active_slots) = definition_bounds(&root, &mut HashMap::new(), 1)?;
        check_depth(depth)?;
        let root_fields = fields.len();
        let mut arrow = ArrowDefinitions {
            names: &parser.names,
            compiled: schema,
            types: HashMap::new(),
        };
        let ArrowDataType::Struct(fields) = arrow.data_type(&root) else {
            return Err(schema_error("nested Arrow schema root must be a struct"));
        };
        let mut python_names = Vec::new();
        python_names
            .try_reserve_exact(parser.names.len())
            .map_err(|_| {
                pyo3::exceptions::PyMemoryError::new_err(
                    "could not reserve nested Python field names",
                )
            })?;
        python_names.extend(
            parser
                .names
                .iter()
                .map(|name| PyString::new(tree.py(), name).unbind()),
        );
        Ok(Self {
            root,
            names: parser.names,
            json_prefixes: parser.json_prefixes,
            python_names,
            max_active_slots,
            root_fields,
            arrow_schema: Arc::new(ArrowSchema::new(fields)),
        })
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
            .and_then(|bytes| bytes.checked_add(path_slots(cap) * size_of::<Segment>()))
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
            let mut normalized = None;
            let build_output = output && workspace.error_count == 0;
            if let Ok(dictionary) = row.cast_exact::<PyDict>() {
                let (valid, replacement) = match (coerce, build_output) {
                    (true, true) => self.scan_struct::<true, true>(
                        &self.root,
                        dictionary,
                        None,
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
                        None,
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
                        None,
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
                        None,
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
                workspace.record(None, ErrorCode::InvalidRow, 0)?;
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
        root_field: Option<u32>,
        path_len: usize,
        slot_start: usize,
        active: &mut [usize; MAX_SCHEMA_DEPTH],
        schema: &CompiledSchema,
        config: RowValidationConfig<'_>,
        workspace: &mut Workspace,
        build_output: bool,
    ) -> PyResult<(bool, Option<Py<PyAny>>)> {
        let Node::Struct {
            fields,
            lookup,
            max_key_chars,
        } = node
        else {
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
        let pending_limit = workspace.max_errors - workspace.issues.len();
        let mut valid = true;
        for (ordinal, (key, item)) in value.iter().enumerate() {
            let exact_string = key.cast_exact::<PyString>().ok();
            let found = if let Some(key) = exact_string {
                lookup_key(key, *max_key_chars, |name| {
                    if fields
                        .get(ordinal)
                        .is_some_and(|field| self.name(field.name_id) == name)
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
                    value: item.clone().unbind(),
                    replacement: None,
                });
            } else {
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
            let (child_valid, replacement) = self.scan_node::<COERCE, OUTPUT>(
                &field.node,
                entry.value.bind(value.py()),
                child_root,
                path_len + 1,
                slot_start + fields.len(),
                active,
                schema,
                config,
                workspace,
                build_output && valid,
            )?;
            valid &= child_valid;
            if let Some(replacement) = replacement {
                entry.replacement = Some(replacement);
                any_changed = true;
            }
            workspace.slots[slot_index] = Some(entry);
        }
        workspace.retain_extras(pending_start, root_field, path_len, value.py())?;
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

    #[allow(clippy::too_many_arguments)]
    fn scan_node<const COERCE: bool, const OUTPUT: bool>(
        &self,
        node: &Node,
        value: &Bound<'_, PyAny>,
        root_field: Option<u32>,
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
                workspace.record(root_field, ErrorCode::NullNotAllowed, path_len)?;
                return Ok((false, None));
            }
            return self.scan_node::<COERCE, OUTPUT>(
                inner,
                value,
                root_field,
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
            Node::Scalar { index, .. } => {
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
                    let (item_valid, replacement) = self.scan_node::<COERCE, OUTPUT>(
                        item,
                        &element,
                        root_field,
                        path_len + 1,
                        slot_start,
                        active,
                        schema,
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
                    workspace.record(root_field, ErrorCode::TypeMismatch, path_len)?;
                    return Ok((false, None));
                };
                self.scan_struct::<COERCE, OUTPUT>(
                    node,
                    dictionary,
                    root_field,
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
            workspace.issues.capacity() * size_of::<NestedIssue>()
                + workspace.path.capacity() * size_of::<Segment>(),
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
        match self.root.as_ref() {
            Node::Struct { fields, .. } => &self.names[fields[index].name_id as usize],
            _ => unreachable!(),
        }
    }

    fn render_path<'py>(
        &self,
        py: Python<'py>,
        issue: &NestedIssue,
    ) -> PyResult<(Bound<'py, PyTuple>, bool)> {
        path_to_tuple(
            py,
            &issue.path[..issue.path_len as usize],
            |id| self.name(id),
            issue.extra_name.as_ref(),
        )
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

fn path_slots(max_errors: usize) -> usize {
    if max_errors == 0 { 0 } else { PATH_CAPACITY }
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
        let mut path = Vec::new();
        let mut pending = Vec::new();
        let mut slots = Vec::new();
        let mut counts = Vec::new();
        issues.try_reserve_exact(config.max_errors).map_err(|_| {
            pyo3::exceptions::PyMemoryError::new_err("could not reserve nested issue samples")
        })?;
        let path_len = path_slots(config.max_errors);
        path.try_reserve_exact(path_len).map_err(|_| {
            pyo3::exceptions::PyMemoryError::new_err("could not reserve nested diagnostic path")
        })?;
        path.resize(path_len, Segment::Empty);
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
            path,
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

    fn can_retain(&self) -> bool {
        self.issues.len() < self.max_errors
    }

    fn descend(&mut self, depth: usize, segment: Segment) -> PyResult<()> {
        if depth >= PATH_CAPACITY {
            return Err(NativeUnsupportedInputError::new_err(
                "nested path exceeds compiled depth limit",
            ));
        }
        if self.can_retain() {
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
        }
    }

    fn record(&mut self, field: Option<u32>, code: ErrorCode, depth: usize) -> PyResult<()> {
        self.count(field, code)?;
        if self.can_retain() {
            let issue = self.issue(field, code, depth);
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
                    issue.extra_name = Some(bounded_extra_name(name.bind(py))?);
                    if depth < PATH_CAPACITY {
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

struct DescriptorParser<'a> {
    json_prefixes: Vec<Option<JsonFieldPrefix>>,
    schema: &'a CompiledSchema,
    names: Vec<String>,
    nodes: usize,
    active: HashSet<usize>,
    definitions: HashMap<usize, Arc<Node>>,
}

impl DescriptorParser<'_> {
    fn charge(&mut self, count: usize) -> PyResult<()> {
        self.nodes = self
            .nodes
            .checked_add(count)
            .filter(|&total| total <= MAX_SCHEMA_NODES)
            .ok_or_else(|| {
                schema_error(format!(
                    "nested schema exceeds the {MAX_SCHEMA_NODES}-node limit"
                ))
            })?;
        Ok(())
    }

    fn parse(
        &mut self,
        value: &Bound<'_, PyAny>,
        depth: usize,
        descriptor_depth: usize,
        allow_nullable: bool,
    ) -> PyResult<Arc<Node>> {
        if descriptor_depth > MAX_DESCRIPTOR_DEPTH {
            return Err(schema_error(
                "nested descriptor exceeds the physical depth limit",
            ));
        }
        let tuple = value
            .cast_exact::<PyTuple>()
            .map_err(|_| schema_error("malformed nested schema node"))?;
        let tag_object = tuple
            .get_item(0)
            .map_err(|_| schema_error("missing nested schema tag"))?;
        let tag = tag_object
            .cast_exact::<PyString>()
            .map_err(|_| schema_error("invalid nested schema tag"))?
            .to_str()
            .map_err(|_| schema_error("invalid nested schema tag"))?;
        if tag == "nullable" {
            if !allow_nullable || tuple.len() != 3 {
                return Err(schema_error("invalid nested nullable wrapper"));
            }
            let nullable = tuple
                .get_item(1)?
                .extract::<bool>()
                .map_err(|_| schema_error("invalid nested nullability flag"))?;
            let inner = self.parse(&tuple.get_item(2)?, depth, descriptor_depth + 1, false)?;
            return Ok(Arc::new(Node::Nullable { nullable, inner }));
        }
        let identity = value.as_ptr().addr();
        if let Some(node) = self.definitions.get(&identity) {
            return Ok(Arc::clone(node));
        }
        if !self.active.insert(identity) {
            return Err(schema_error("recursive nested schema descriptor"));
        }
        self.charge(1)?;
        let node = self.definition(tuple, tag, depth, descriptor_depth)?;
        self.active.remove(&identity);
        let node = Arc::new(node);
        self.definitions.insert(identity, Arc::clone(&node));
        Ok(node)
    }

    fn definition(
        &mut self,
        tuple: &Bound<'_, PyTuple>,
        tag: &str,
        depth: usize,
        descriptor_depth: usize,
    ) -> PyResult<Node> {
        match tag {
            "struct" if tuple.len() == 2 => {
                let level = depth
                    .checked_add(1)
                    .ok_or_else(|| schema_error("nested schema depth overflow"))?;
                check_depth(level)?;
                let declarations = tuple
                    .get_item(1)?
                    .cast_into_exact::<PyTuple>()
                    .map_err(|_| schema_error("malformed nested field declarations"))?;
                if declarations.is_empty() {
                    return Err(schema_error(
                        "nested structs must declare at least one field",
                    ));
                }
                self.charge(declarations.len())?;
                let mut fields = Vec::new();
                let mut lookup = HashMap::new();
                let mut max_key_chars = 0;
                fields.try_reserve_exact(declarations.len()).map_err(|_| {
                    pyo3::exceptions::PyMemoryError::new_err("could not reserve nested fields")
                })?;
                lookup.try_reserve(declarations.len()).map_err(|_| {
                    pyo3::exceptions::PyMemoryError::new_err(
                        "could not reserve nested field lookup",
                    )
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
                    max_key_chars = max_key_chars.max(name.chars().count());
                    let name_id = u32::try_from(self.names.len())
                        .map_err(|_| schema_error("nested field name table exceeds u32"))?;
                    self.names.try_reserve(1).map_err(|_| {
                        pyo3::exceptions::PyMemoryError::new_err(
                            "could not reserve nested field names",
                        )
                    })?;
                    self.names.push(name.clone());
                    self.json_prefixes.try_reserve(1).map_err(|_| {
                        pyo3::exceptions::PyMemoryError::new_err(
                            "could not reserve JSON field prefixes",
                        )
                    })?;
                    self.json_prefixes.push(None);
                    let child =
                        self.parse(&pair.get_item(1)?, level, descriptor_depth + 1, true)?;
                    lookup.insert(name.clone(), fields.len());
                    let unescaped_json_name = !name
                        .bytes()
                        .any(|byte| byte < 0x20 || matches!(byte, b'"' | b'\\'));
                    if unescaped_json_name {
                        self.json_prefixes[name_id as usize] =
                            JsonFieldPrefix::compile(&name, &child);
                    }
                    fields.push(Field {
                        name_id,
                        unescaped_json_name,
                        node: child,
                    });
                }
                Ok(Node::Struct {
                    fields,
                    lookup,
                    max_key_chars,
                })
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
                self.charge(1)?;
                let item = self.parse(&tuple.get_item(3)?, level, descriptor_depth + 1, true)?;
                Ok(Node::List {
                    minimum,
                    maximum,
                    item,
                })
            }
            "scalar" if tuple.len() == 2 => {
                let index = tuple
                    .get_item(1)?
                    .extract::<usize>()
                    .map_err(|_| schema_error("invalid nested scalar index"))?;
                let field = self.schema.field(index).ok_or_else(|| {
                    schema_error("nested scalar references an unknown compiled field")
                })?;
                let json_text_rule = if !field.spec().primitive.is_text() {
                    JsonTextRule::General
                } else {
                    match field.scalar_rules() {
                        None => JsonTextRule::Unconstrained,
                        Some(rules) if rules.is_only_minimum_one_char() => JsonTextRule::NonEmpty,
                        Some(_) => JsonTextRule::General,
                    }
                };
                Ok(Node::Scalar {
                    index,
                    json_text_rule,
                })
            }
            _ => Err(schema_error("unknown or malformed nested schema node")),
        }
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
        value
            .extract::<usize>()
            .map(Some)
            .map_err(|_| schema_error("invalid list length bound"))
    }
}

fn definition_bounds(
    node: &Arc<Node>,
    memo: &mut HashMap<usize, (usize, usize)>,
    descriptor_depth: usize,
) -> PyResult<(usize, usize)> {
    if descriptor_depth > MAX_DESCRIPTOR_DEPTH {
        return Err(schema_error(
            "nested descriptor exceeds the physical depth limit",
        ));
    }
    let address = Arc::as_ptr(node).addr();
    if let Some(&bounds) = memo.get(&address) {
        return Ok(bounds);
    }
    let child_depth = descriptor_depth + 1;
    let bounds = match node.as_ref() {
        Node::Struct { fields, .. } => {
            let (mut depth, mut slots) = (0, 0);
            for field in fields {
                let (child_level, child_slots) = definition_bounds(&field.node, memo, child_depth)?;
                depth = depth.max(child_level);
                slots = slots.max(child_slots);
            }
            (
                depth + 1,
                fields
                    .len()
                    .checked_add(slots)
                    .ok_or_else(|| schema_error("nested active field slot count overflow"))?,
            )
        }
        Node::List { item, .. } => {
            let (depth, slots) = definition_bounds(item, memo, child_depth)?;
            (depth + 1, slots)
        }
        Node::Nullable { inner, .. } => definition_bounds(inner, memo, child_depth)?,
        Node::Scalar { .. } => (0, 0),
    };
    check_depth(bounds.0)?;
    memo.insert(address, bounds);
    Ok(bounds)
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
