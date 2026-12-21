//! Nested fixed-schema JSON validation for Phase 0.7.
use crate::row_engine as licanius_core;

use std::{convert::Infallible, mem::size_of};

use licanius_core::{
    CompiledField, CompiledSchema, CoreError, ErrorCode, PatternScratch, PrimitiveType,
    ScalarValue, checked_count_add,
};

use super::schema::{JsonPrefixValue, JsonTextRule, NestedJsonFields};
use licanius_core::nested::{
    CapturedName, Field, MAX_SCHEMA_DEPTH as MAX_PATH, NestedIssue, NestedSchema, Node,
    Segment as PathSegment,
};
use licanius_core::predicate::Capture;
use licanius_core::scalar_conversion::{parse_json_number, parse_text_value};

use super::predicate::Captured;
use super::reader::{JsonReader, ObjectKeys, ReadError, ReaderWorkspace};
use super::schema::OutputValue;
use super::{JsonComponents, JsonError, is_numeric_or_bool};

#[derive(Clone, Copy)]
struct Location {
    root_field: Option<u32>,
    depth: u8,
    json_depth: usize,
}

impl Location {
    const ROOT: Self = Self {
        root_field: None,
        depth: 0,
        json_depth: 1,
    };
}

#[derive(Clone, Copy)]
struct StructContext {
    location: Location,
    valid_before: u64,
}

struct FieldKey {
    offset: usize,
    index: Option<usize>,
}

#[derive(Clone, Copy)]
struct ValidNumber {
    index: usize,
    prefix: [u8; 4],
    width: usize,
    value: ScalarValue,
}

#[derive(Default)]
struct Checkpoint {
    issues: Vec<NestedIssue>,
    count: u64,
    conflict: Option<ErrorCode>,
}

pub(super) struct Workspace {
    checkpoints: Vec<Checkpoint>,
    validated: [Option<ValidNumber>; 8],
    pub(super) issues: Vec<NestedIssue>,
    pub(super) path: Vec<PathSegment>,
    slots: Vec<Option<usize>>,
    row_operands: Vec<Captured>,
    item_operands: Vec<Captured>,
    cursor: usize,
    pub(super) reader: ReaderWorkspace,
    pub(super) pattern: PatternScratch,
    pub(super) rows_examined: u64,
    pub(super) error_count: u64,
    max_errors: usize,
    pub(super) managed_bytes: usize,
    pub(super) exact_bytes: usize,
    predicate_stack_bytes: usize,
    pub(super) output_scratch: usize,
}

fn path_segments(schema: &CompiledSchema, max_errors: usize) -> usize {
    if max_errors == 0 && schema.predicates().is_none() {
        0
    } else {
        MAX_PATH
    }
}

fn operand_slots(schema: &CompiledSchema) -> (usize, usize) {
    schema
        .predicates()
        .map_or((0, 0), |plan| plan.host_operand_slots())
}

fn operand_bytes(stack: usize, (row, item): (usize, usize)) -> Option<usize> {
    row.checked_add(item)?
        .checked_mul(size_of::<Captured>())?
        .checked_add(stack)
}

pub(super) fn estimate_workspace(
    schema: &CompiledSchema,
    declaration: &crate::nested_schema::NestedDeclaration,
    max_errors: usize,
    conversion: usize,
) -> Result<JsonComponents, &'static str> {
    let (json_string, json_keys, json_state) =
        ReaderWorkspace::planned_bytes().ok_or("managed JSON workspace size overflow")?;
    let full_sample_bytes = max_errors
        .checked_mul(size_of::<NestedIssue>())
        .ok_or("managed JSON workspace size overflow")?;
    let sample_path_bytes = max_errors
        .checked_mul(size_of::<[PathSegment; MAX_PATH]>())
        .ok_or("nested path workspace size overflow")?;
    let sample = full_sample_bytes
        .checked_sub(sample_path_bytes)
        .ok_or("nested sample workspace size overflow")?;
    let nested_path_bytes = sample_path_bytes
        .checked_add(path_segments(schema, max_errors) * size_of::<PathSegment>())
        .ok_or("nested path workspace size overflow")?;
    let field_capacity = declaration.logical.max_active_slots();
    let limits = &declaration.json.checkpoints;
    let staging = limits
        .iter()
        .try_fold(0usize, |total, scalar| {
            let cap = if *scalar {
                max_errors.min(1)
            } else {
                max_errors
            };
            total
                .checked_add(size_of::<Checkpoint>())?
                .checked_add(cap.checked_mul(size_of::<NestedIssue>())?)
        })
        .ok_or("JSON checkpoint size overflow")?;
    let member_span_bytes = field_capacity
        .checked_mul(size_of::<Option<usize>>())
        .and_then(|bytes| bytes.checked_add(staging))
        .ok_or("nested member workspace size overflow")?;
    let report = size_of::<Workspace>();
    let text_scratch = PatternScratch::required_bytes(schema.max_pattern_states())
        .ok_or("nested text workspace size overflow")?;
    let plan = JsonComponents {
        max_errors,
        field_capacity,
        seen_capacity: 0,
        output_capacity: 0,
        sample_capacity: max_errors,
        extra_capacity: 0,
        report,
        sample,
        extra_samples: 0,
        field_view: 0,
        conversion,
        json_string,
        json_keys,
        json_state: json_state
            .checked_add(licanius_core::exact::arithmetic_bytes(schema))
            .ok_or("nested JSON arithmetic workspace size overflow")?,
        nested_path_bytes,
        member_span_bytes,
        predicate_bytes: operand_bytes(
            licanius_core::predicate::stack_bytes(schema),
            operand_slots(schema),
        )
        .ok_or("nested JSON predicate workspace size overflow")?,
        text_scratch,
    };
    plan.total().ok_or("managed JSON workspace size overflow")?;
    Ok(plan)
}

impl Workspace {
    pub(super) fn new(
        schema: &CompiledSchema,
        json: &NestedJsonFields,
        plan: JsonComponents,
        memory_budget: usize,
    ) -> Result<Self, CoreError> {
        let required = plan.total().ok_or(CoreError::WorkspaceOverflow)?;
        let budget_failure = |required_bytes| CoreError::MemoryBudget {
            required_bytes,
            budget_bytes: memory_budget,
        };
        if required > memory_budget {
            return Err(budget_failure(required));
        }
        let mut issues = Vec::new();
        issues
            .try_reserve_exact(plan.max_errors)
            .map_err(|_| budget_failure(required))?;
        let mut path = Vec::new();
        let path_len = path_segments(schema, plan.max_errors);
        path.try_reserve_exact(path_len)
            .map_err(|_| budget_failure(required))?;
        path.resize(path_len, PathSegment::Empty);
        let mut slots = Vec::new();
        slots
            .try_reserve_exact(plan.field_capacity)
            .map_err(|_| budget_failure(required))?;
        let (row_slots, item_slots) = operand_slots(schema);
        let reserve_operands = |count| {
            let mut slots = Vec::new();
            slots
                .try_reserve_exact(count)
                .map_err(|_| budget_failure(required))?;
            slots.resize(count, Captured::Unavailable);
            Ok(slots)
        };
        let mut checkpoints = Vec::new();
        checkpoints
            .try_reserve_exact(json.checkpoints.len())
            .map_err(|_| budget_failure(required))?;
        for scalar in &json.checkpoints {
            let mut checkpoint = Checkpoint::default();
            let cap = if *scalar {
                plan.max_errors.min(1)
            } else {
                plan.max_errors
            };
            checkpoint
                .issues
                .try_reserve_exact(cap)
                .map_err(|_| budget_failure(required))?;
            checkpoints.push(checkpoint);
        }
        let workspace = Self {
            checkpoints,
            validated: [None; 8],
            issues,
            path,
            slots,
            row_operands: reserve_operands(row_slots)?,
            item_operands: reserve_operands(item_slots)?,
            cursor: 0,
            reader: ReaderWorkspace::try_new().map_err(|_| budget_failure(required))?,
            pattern: PatternScratch::try_new(schema.max_pattern_states())?,
            rows_examined: 0,
            error_count: 0,
            max_errors: plan.max_errors,
            managed_bytes: 0,
            exact_bytes: licanius_core::exact::arithmetic_bytes(schema),
            predicate_stack_bytes: licanius_core::predicate::stack_bytes(schema),
            output_scratch: plan.conversion,
        };
        let mut workspace = workspace;
        workspace.managed_bytes = workspace
            .checked_managed_bytes()
            .ok_or(CoreError::WorkspaceOverflow)?;
        if workspace.managed_bytes > memory_budget {
            return Err(budget_failure(workspace.managed_bytes));
        }
        Ok(workspace)
    }

    fn checked_managed_bytes(&self) -> Option<usize> {
        [
            size_of::<Self>(),
            self.issues
                .capacity()
                .checked_mul(size_of::<NestedIssue>())?,
            self.path.capacity().checked_mul(size_of::<PathSegment>())?,
            self.member_span_bytes()?,
            self.predicate_bytes()?,
            self.reader.managed_bytes(),
            self.exact_bytes,
            self.pattern.bytes(),
            self.output_scratch,
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
    }

    fn can_retain(&self) -> bool {
        self.cursor < self.max_errors
    }

    // During an unordered object, later declarations may already occupy
    // the suffix. Evict only its last detail, never exceed the reserved cap.
    fn insert(&mut self, position: usize, issue: NestedIssue) {
        if self.issues.len() == self.max_errors {
            self.issues.pop();
        }
        self.issues.insert(position, issue);
        self.cursor = (self.cursor + 1).min(self.max_errors);
    }

    fn begin_row(&mut self) {
        debug_assert_eq!(self.cursor, self.issues.len());
        debug_assert!(self.slots.is_empty());
    }

    pub(super) fn member_span_bytes(&self) -> Option<usize> {
        let slots = self
            .slots
            .capacity()
            .checked_mul(size_of::<Option<usize>>())?;
        let base = slots.checked_add(
            self.checkpoints
                .capacity()
                .checked_mul(size_of::<Checkpoint>())?,
        )?;
        self.checkpoints.iter().try_fold(base, |sum, checkpoint| {
            sum.checked_add(
                checkpoint
                    .issues
                    .capacity()
                    .checked_mul(size_of::<NestedIssue>())?,
            )
        })
    }

    pub(super) fn predicate_bytes(&self) -> Option<usize> {
        operand_bytes(
            self.predicate_stack_bytes,
            (self.row_operands.capacity(), self.item_operands.capacity()),
        )
    }

    fn open_slots(&mut self, width: usize) -> Result<usize, ReadError> {
        let base = self.slots.len();
        let end = base.checked_add(width).ok_or(ReadError::CountOverflow)?;
        if end > self.slots.capacity() {
            return Err(ReadError::CountOverflow);
        }
        self.slots.resize(end, None);
        Ok(base)
    }
}

pub(super) trait Output {
    const MATCH_ORDERED_PREFIXES: bool = false;
    type Value;
    type Object;
    type List;
    type Error;

    fn exceeded(&self) -> bool {
        false
    }
    fn object(&self) -> Self::Object;
    fn list(&self) -> Self::List;
    fn object_value(&self, object: Self::Object) -> Self::Value;
    fn list_value(&self, list: Self::List) -> Self::Value;
    fn append(&self, list: &Self::List, value: Self::Value) -> Result<(), Self::Error>;
    fn set(
        &self,
        object: &Self::Object,
        name_id: u32,
        value: Self::Value,
    ) -> Result<(), Self::Error>;
    fn leaf(&self, index: usize, leaf: OutputValue<'_>) -> Result<Self::Value, Self::Error>;
    fn decoded_text(
        &self,
        _index: usize,
        _bytes: &[u8],
    ) -> Result<Option<Self::Value>, Self::Error> {
        Ok(None)
    }

    fn plain_text<F: FnMut() -> bool>(
        &self,
        _index: usize,
        _reader: &mut JsonReader<'_, F>,
        _nonempty: bool,
    ) -> Result<Option<Self::Value>, Self::Error> {
        Ok(None)
    }
    fn order(&self, _object: &Self::Object, _fields: &[Field]) -> Result<(), Self::Error> {
        Ok(())
    }
    fn discard(&self);
}

pub(super) struct ReportOnly;

impl Output for ReportOnly {
    type Value = ();
    type Object = ();
    type List = ();
    type Error = Infallible;

    fn object(&self) {}
    fn list(&self) {}
    fn object_value(&self, (): ()) {}
    fn list_value(&self, (): ()) {}
    fn append(&self, (): &(), (): ()) -> Result<(), Infallible> {
        Ok(())
    }
    fn set(&self, (): &(), _: u32, (): ()) -> Result<(), Infallible> {
        Ok(())
    }
    fn leaf(&self, _: usize, _: OutputValue<'_>) -> Result<(), Infallible> {
        Ok(())
    }

    fn discard(&self) {}
}

pub(super) struct Scanner<'a, O: Output, F> {
    pub(super) reader: JsonReader<'a, F>,
    pub(super) schema: &'a CompiledSchema,
    pub(super) nested: &'a NestedSchema,
    pub(super) json_fields: &'a NestedJsonFields,
    pub(super) workspace: &'a mut Workspace,
    pub(super) builder: O,
    pub(super) coerce: bool,
    pub(super) max_rows: Option<usize>,
    pub(super) output: Option<O::List>,
}

impl<O: Output, F: FnMut() -> bool> Scanner<'_, O, F> {
    pub(super) fn scan(&mut self) -> Result<(), JsonError<O::Error>> {
        if !self.reader.begin_document()? {
            return Ok(());
        }
        let mut row = 0usize;
        loop {
            self.reader.checkpoint()?;
            if self.output.is_some() && self.builder.exceeded() {
                self.discard_output();
            }
            let kind = self
                .reader
                .begin_record(&mut self.workspace.reader, row, self.max_rows)?;
            self.workspace.begin_row();
            let before = self.workspace.error_count;
            let row_output = if matches!(kind, super::reader::RecordKind::Object) {
                self.scan_node(self.nested.root(), Location::ROOT)?
            } else {
                self.reader.skip_value(&mut self.workspace.reader, 1)?;
                self.record(Location::ROOT, ErrorCode::InvalidRow)?;
                None
            };
            self.workspace.rows_examined = self
                .workspace
                .rows_examined
                .checked_add(1)
                .ok_or(JsonError::CountOverflow)?;
            if self.workspace.error_count == before
                && let (Some(output), Some(row_output)) = (&self.output, row_output)
            {
                self.builder
                    .append(output, row_output)
                    .map_err(JsonError::Output)?;
            }
            row = row.checked_add(1).ok_or(JsonError::CountOverflow)?;
            if !self.reader.finish_record()? {
                return Ok(());
            }
        }
    }

    #[inline(always)]
    fn descend(
        &mut self,
        location: Location,
        segment: PathSegment,
        field: Option<u32>,
    ) -> Result<Location, JsonError<O::Error>> {
        let depth = usize::from(location.depth);
        if depth >= MAX_PATH {
            return Err(ReadError::Limit {
                name: "max_depth",
                value: MAX_PATH,
            }
            .into());
        }
        if self.schema.predicates().is_some() || self.workspace.can_retain() {
            self.workspace.path[depth] = segment;
        }
        Ok(Location {
            root_field: location.root_field.or(field),
            depth: location.depth + 1,
            json_depth: location.json_depth + 1,
        })
    }

    fn issue(&self, location: Location, code: ErrorCode) -> NestedIssue {
        let mut path = [PathSegment::Empty; MAX_PATH];
        let depth = usize::from(location.depth);
        path[..depth].copy_from_slice(&self.workspace.path[..depth]);
        NestedIssue {
            row: self.workspace.rows_examined,
            field_index: location.root_field,
            code,
            path,
            path_len: location.depth,
            extra_name: None,
            component: None,
            rule: None,
        }
    }

    fn count_finding(&mut self) -> Result<(), JsonError<O::Error>> {
        self.workspace.error_count =
            checked_count_add(self.workspace.error_count, 1).ok_or(JsonError::CountOverflow)?;
        self.discard_output();
        Ok(())
    }

    fn discard_output(&mut self) {
        if self.output.take().is_some() {
            self.builder.discard();
        }
    }

    fn record(&mut self, location: Location, code: ErrorCode) -> Result<(), JsonError<O::Error>> {
        self.count_finding()?;
        if self.workspace.can_retain() {
            let issue = self.issue(location, code);
            self.workspace.insert(self.workspace.cursor, issue);
        }
        Ok(())
    }

    fn scan_node(
        &mut self,
        node: &Node,
        location: Location,
    ) -> Result<Option<O::Value>, JsonError<O::Error>> {
        self.reader.checkpoint()?;
        if let Node::Nullable { nullable, inner } = node {
            if self.reader.peek() == Some(b'n') {
                self.reader.parse_literal(b"null")?;
                if *nullable {
                    return self.box_leaf(0, OutputValue::Null);
                }
                self.record(location, ErrorCode::NullNotAllowed)?;
                return Ok(None);
            }
            return self.scan_node(inner, location);
        }
        match node {
            Node::Struct { fields, lookup, .. } => {
                if self.reader.peek() != Some(b'{') {
                    self.reader
                        .skip_value(&mut self.workspace.reader, location.json_depth)?;
                    self.record(location, ErrorCode::TypeMismatch)?;
                    return Ok(None);
                }
                let depth = usize::from(location.depth);
                let scope = self.schema.predicates().and_then(|plan| {
                    if depth == 0 {
                        Some((plan.row(), true))
                    } else {
                        plan.item(&self.workspace.path[..depth])
                            .map(|scope| (scope, false))
                    }
                });
                let position = self.workspace.cursor;
                if let Some((scope, row)) = scope {
                    if row {
                        self.workspace.row_operands[..scope.references().len()]
                            .fill(Captured::Unavailable);
                    } else {
                        self.workspace.item_operands[..scope.references().len()]
                            .fill(Captured::Unavailable);
                    }
                }
                let value = self.scan_struct(
                    fields,
                    lookup,
                    StructContext {
                        location,
                        valid_before: self.workspace.error_count,
                    },
                )?;
                if let Some((scope, row)) = scope
                    && self.finish_predicates(scope, row, location, position)?
                {
                    return Ok(None);
                }
                Ok(value)
            }
            Node::List {
                minimum,
                maximum,
                item,
            } => {
                if self.reader.peek() != Some(b'[') {
                    self.reader
                        .skip_value(&mut self.workspace.reader, location.json_depth)?;
                    self.record(location, ErrorCode::TypeMismatch)?;
                    return Ok(None);
                }
                let mut closed = self
                    .reader
                    .begin_array(&mut self.workspace.reader, location.json_depth)?;
                let position = self.workspace.cursor;
                let mut length = 0usize;
                let mut output_list = self.output.as_ref().map(|_| self.builder.list());
                while !closed {
                    // The next item establishes an excess length. Stop building
                    // output now, while retaining the length finding at close.
                    if output_list.is_some() && *maximum == Some(length) {
                        self.discard_output();
                        output_list = None;
                    }
                    let child = self.descend(location, PathSegment::Index(length), None)?;
                    let item_value = self.scan_node(item, child)?;
                    if let (Some(list), Some(value)) = (&output_list, item_value) {
                        self.builder
                            .append(list, value)
                            .map_err(JsonError::Output)?;
                    } else if self.workspace.error_count != 0 {
                        output_list = None;
                    }
                    length = length.checked_add(1).ok_or(JsonError::CountOverflow)?;
                    closed = self.reader.finish_array_item(&mut self.workspace.reader)?;
                }
                let code = if minimum.is_some_and(|limit| length < limit) {
                    Some(ErrorCode::MinLength)
                } else if maximum.is_some_and(|limit| length > limit) {
                    Some(ErrorCode::MaxLength)
                } else {
                    None
                };
                if let Some(code) = code {
                    self.count_finding()?;
                    if position < self.workspace.max_errors {
                        // Children only write below this list's path. The list
                        // can still replace a child in a now-full prefix.
                        let issue = self.issue(location, code);
                        self.workspace.insert(position, issue);
                    }
                }
                if self.workspace.error_count != 0 {
                    output_list = None;
                }
                Ok(output_list.map(|value| self.builder.list_value(value)))
            }
            Node::Scalar { index } => {
                self.scan_scalar(*index, self.json_fields.text_rule(*index), location)
            }
            Node::Nullable { .. } => Err(JsonError::Core(CoreError::Execution(
                "invalid nested JSON nullability",
            ))),
        }
    }

    fn decoded_key(&self) -> Result<&str, ReadError> {
        std::str::from_utf8(&self.workspace.reader.string_scratch)
            .map_err(|_| self.reader.syntax_error())
    }

    #[inline(always)]
    fn decoded_field_index(
        &self,
        fields: &[Field],
        lookup: &std::collections::HashMap<String, usize>,
    ) -> Result<Option<usize>, ReadError> {
        let name = self.decoded_key()?;
        // Avoid hashing decoded keys for small objects. Bound the linear
        // search so wider schemas retain the compiled lookup table.
        Ok(if fields.len() <= 4 {
            fields
                .iter()
                .position(|field| self.nested.name(field.name_id) == name)
        } else {
            lookup.get(name).copied()
        })
    }

    fn read_unordered_key(
        &mut self,
        fields: &[Field],
        lookup: &std::collections::HashMap<String, usize>,
    ) -> Result<FieldKey, ReadError> {
        // The hint only filters candidates. Match the full name and quotes
        // before consuming any input. Bound speculative work on long aliases.
        if fields.len() <= 4
            && let Some(first) = self.reader.key_hint(0)
        {
            for (index, field) in fields.iter().enumerate() {
                if let Some(name) = self.json_fields.plain_name(field.name_id)
                    && name.len() <= 32
                    && name.as_bytes().first() == Some(&first)
                    && let Some(offset) = self.reader.match_key(name)?
                {
                    return Ok(FieldKey {
                        offset,
                        index: Some(index),
                    });
                }
            }
        }
        let offset = self.reader.decode_object_key(&mut self.workspace.reader)?;
        Ok(FieldKey {
            offset,
            index: self.decoded_field_index(fields, lookup)?,
        })
    }

    #[inline(always)]
    fn read_field_key(
        &mut self,
        fields: &[Field],
        lookup: &std::collections::HashMap<String, usize>,
        expected: usize,
    ) -> Result<FieldKey, ReadError> {
        if let Some(field) = fields.get(expected)
            && let Some(name) = self.json_fields.plain_name(field.name_id)
            && let Some(offset) = self.reader.match_key(name)?
        {
            return Ok(FieldKey {
                offset,
                index: Some(expected),
            });
        }
        let offset = self.reader.decode_object_key(&mut self.workspace.reader)?;
        Ok(FieldKey {
            offset,
            index: self.decoded_field_index(fields, lookup)?,
        })
    }

    fn scan_struct(
        &mut self,
        fields: &[Field],
        lookup: &std::collections::HashMap<String, usize>,
        context: StructContext,
    ) -> Result<Option<O::Value>, JsonError<O::Error>> {
        let (keys, empty) = self
            .reader
            .begin_object(&mut self.workspace.reader, context.location.json_depth)?;
        let mut output_object = self.output.as_ref().map(|_| self.builder.object());
        let mut processed = 0usize;
        let mut closed = empty;

        if !closed && self.json_fields.policies.contains_key(&fields[0].name_id) {
            let offset = self.reader.decode_object_key(&mut self.workspace.reader)?;
            self.scan_tail(
                fields,
                lookup,
                context,
                0,
                FieldKey {
                    offset,
                    index: None,
                },
                keys,
                &mut output_object,
            )?;
            return Ok(output_object.map(|value| self.builder.object_value(value)));
        }

        // An exact prefix proves the next declared key and the value's token kind.
        // Any miss leaves the cursor at the key for the general object loop below.
        while O::MATCH_ORDERED_PREFIXES
            && self.schema.predicates().is_none()
            && !closed
            && let Some(object) = &output_object
            && let Some(field) = fields.get(processed)
            && let Some(prefix) = self.json_fields.prefix(field.name_id)
            && usize::from(context.location.depth) < MAX_PATH
            && self.reader.match_field_prefix(&prefix.bytes)?
        {
            self.reader.checkpoint_field_and_value()?;
            let value = match prefix.kind {
                JsonPrefixValue::Number { index } => {
                    let slot = index % self.workspace.validated.len();
                    if let Some(entry) = self.workspace.validated[slot]
                        && entry.index == index
                        && self.reader.number_prefix() == Some(entry.prefix)
                        && self.reader.advance_valid_number(entry.width)
                    {
                        self.box_leaf(0, OutputValue::Scalar(entry.value))?
                    } else {
                        let child = self.descend(
                            context.location,
                            PathSegment::Field(field.name_id),
                            Some(processed as u32),
                        )?;
                        self.scan_scalar_fallback(index, child, false, false)?
                    }
                }
                JsonPrefixValue::Object => {
                    let child = self.descend(
                        context.location,
                        PathSegment::Field(field.name_id),
                        Some(processed as u32),
                    )?;
                    let Node::Nullable { inner, .. } = field.node.as_ref() else {
                        return Err(self.reader.syntax_error().into());
                    };
                    let Node::Struct { fields, lookup, .. } = inner.as_ref() else {
                        return Err(self.reader.syntax_error().into());
                    };
                    self.scan_struct(
                        fields,
                        lookup,
                        StructContext {
                            location: child,
                            valid_before: self.workspace.error_count,
                        },
                    )?
                }
                JsonPrefixValue::Text { index, nonempty } => {
                    if let Some(value) = self
                        .builder
                        .plain_text(index, &mut self.reader, nonempty)
                        .map_err(JsonError::Output)?
                    {
                        Some(value)
                    } else {
                        let child = self.descend(
                            context.location,
                            PathSegment::Field(field.name_id),
                            Some(processed as u32),
                        )?;
                        self.scan_scalar_fallback(index, child, nonempty, true)?
                    }
                }
            };
            if let Some(value) = value {
                self.builder
                    .set(object, field.name_id, value)
                    .map_err(JsonError::Output)?;
            } else if self.workspace.error_count != context.valid_before {
                output_object = None;
            }
            processed += 1;
            closed = self
                .reader
                .finish_object_member(&mut self.workspace.reader)?;
        }
        while !closed {
            let key = self.read_field_key(fields, lookup, processed)?;
            if key.index == Some(processed) {
                let field = &fields[processed];
                self.reader.require_colon()?;
                let child = self.descend(
                    context.location,
                    PathSegment::Field(field.name_id),
                    Some(processed as u32),
                )?;
                let value = self.scan_captured_field(&field.node, child)?;
                if let (Some(object), Some(value)) = (&output_object, value) {
                    self.builder
                        .set(object, field.name_id, value)
                        .map_err(JsonError::Output)?;
                } else if self.workspace.error_count != context.valid_before {
                    output_object = None;
                }
                processed += 1;
                closed = self
                    .reader
                    .finish_object_member(&mut self.workspace.reader)?;
                continue;
            }

            self.scan_tail(
                fields,
                lookup,
                context,
                processed,
                key,
                keys,
                &mut output_object,
            )?;
            return Ok(output_object.map(|value| self.builder.object_value(value)));
        }
        for (index, field) in fields.iter().enumerate().skip(processed) {
            let child = self.descend(
                context.location,
                PathSegment::Field(field.name_id),
                Some(index as u32),
            )?;
            self.record(child, ErrorCode::MissingField)?;
            output_object = None;
        }
        Ok(output_object.map(|value| self.builder.object_value(value)))
    }

    #[allow(clippy::too_many_arguments)]
    fn scan_tail(
        &mut self,
        fields: &[Field],
        lookup: &std::collections::HashMap<String, usize>,
        context: StructContext,
        first: usize,
        mut key: FieldKey,
        keys: ObjectKeys,
        output: &mut Option<O::Object>,
    ) -> Result<(), JsonError<O::Error>> {
        // Visit every value once. Slots hold retained prefix lengths, not
        // input offsets. A child may insert before a previously seen sibling.
        let base = self.workspace.open_slots(fields.len())?;
        let start = self.workspace.cursor;
        let mut end = start;
        let mut expected = first;
        let mut reorder = false;
        let policy = self.json_fields.policies.get(&fields[0].name_id);
        loop {
            let mut ignore = false;
            let mut forbidden = false;
            if let Some(policy) = policy {
                self.reader
                    .track_decoded_key(&mut self.workspace.reader, keys, key.offset)?;
                let name = self.decoded_key()?;
                if let Some(&(index, disabled)) = policy.names.get(name) {
                    key.index = Some(index);
                    forbidden = disabled;
                } else {
                    ignore = policy.excluded.get(name).copied().unwrap_or(policy.ignore);
                }
            }
            if output.is_some()
                && let Some(index) = key.index
            {
                reorder |= expected != index;
                expected += 1;
            }
            if ignore {
                self.reader.require_colon()?;
                self.reader
                    .skip_value(&mut self.workspace.reader, context.location.json_depth + 1)?;
            } else if let Some(index) = key.index
                && let Some(slot) = policy.and_then(|p| p.tentative[index])
            {
                let seen = self.workspace.slots[base + index].replace(0).is_some();
                self.reader.require_colon()?;
                let field = &fields[index];
                let value =
                    self.tentative_field(context.location, field, index, slot, seen, forbidden)?;
                if let (Some(object), Some(value)) = (output.as_ref(), value) {
                    self.builder
                        .set(object, field.name_id, value)
                        .map_err(JsonError::Output)?;
                }
            } else if let Some(index) = key.index {
                if index < first || self.workspace.slots[base + index].is_some() {
                    return Err(ReadError::Document {
                        code: "duplicate_key",
                        offset: key.offset,
                    }
                    .into());
                }
                self.reader.require_colon()?;
                let position = if start == end {
                    start
                } else {
                    (start
                        + self.workspace.slots[base + first..base + index]
                            .iter()
                            .flatten()
                            .sum::<usize>())
                    .min(self.workspace.max_errors)
                };
                self.workspace.cursor = position;
                let field = &fields[index];
                let child = self.descend(
                    context.location,
                    PathSegment::Field(field.name_id),
                    Some(index as u32),
                )?;
                let value = self.scan_captured_field(&field.node, child)?;
                let retained = self.workspace.cursor - position;
                self.workspace.slots[base + index] = Some(retained);
                end = (end + retained).min(self.workspace.max_errors);
                if let (Some(object), Some(value)) = (output.as_ref(), value) {
                    self.builder
                        .set(object, field.name_id, value)
                        .map_err(JsonError::Output)?;
                }
            } else {
                if policy.is_none() {
                    self.reader
                        .track_decoded_key(&mut self.workspace.reader, keys, key.offset)?;
                }
                self.workspace.cursor = end;
                self.count_finding()?;
                if self.workspace.can_retain() {
                    let mut issue = self.issue(context.location, ErrorCode::ExtraField);
                    if usize::from(issue.path_len) < MAX_PATH {
                        issue.path[usize::from(issue.path_len)] = PathSegment::Extra;
                        issue.path_len += 1;
                    }
                    issue.extra_name = Some(CapturedName::new(self.decoded_key()?));
                    self.workspace.insert(end, issue);
                    end = self.workspace.cursor;
                }
                self.reader.require_colon()?;
                self.reader
                    .skip_value(&mut self.workspace.reader, context.location.json_depth + 1)?;
            }
            if self.workspace.error_count != context.valid_before {
                *output = None;
            }
            if self
                .reader
                .finish_object_member(&mut self.workspace.reader)?
            {
                break;
            }
            key = if policy.is_some() {
                FieldKey {
                    offset: self.reader.decode_object_key(&mut self.workspace.reader)?,
                    index: None,
                }
            } else {
                self.read_unordered_key(fields, lookup)?
            };
        }
        self.workspace.reader.close_object_keys(keys);
        self.workspace.cursor = start;
        for (index, field) in fields.iter().enumerate().skip(first) {
            if let Some(retained) = self.workspace.slots[base + index] {
                if let Some(slot) = policy.and_then(|p| p.tentative[index]) {
                    let checkpoint = &mut self.workspace.checkpoints[slot];
                    self.workspace.error_count =
                        checked_count_add(self.workspace.error_count, checkpoint.count)
                            .ok_or(JsonError::CountOverflow)?;
                    let take = checkpoint
                        .issues
                        .len()
                        .min(self.workspace.max_errors - self.workspace.cursor);
                    if take > 0 {
                        let issues = &mut self.workspace.issues;
                        issues.truncate(self.workspace.max_errors - take);
                        issues.extend(checkpoint.issues.drain(..take));
                        issues[self.workspace.cursor..].rotate_right(take);
                        self.workspace.cursor += take;
                        end = (end + take).min(self.workspace.max_errors);
                    }
                    if checkpoint.count != 0 {
                        *output = None;
                    }
                    checkpoint.issues.clear();
                    checkpoint.count = 0;
                    checkpoint.conflict = None;
                }
                self.workspace.cursor =
                    (self.workspace.cursor + retained).min(self.workspace.max_errors);
            } else {
                let child = self.descend(
                    context.location,
                    PathSegment::Field(field.name_id),
                    Some(index as u32),
                )?;
                self.record(child, ErrorCode::MissingField)?;
                end = (end + 1).min(self.workspace.max_errors);
                *output = None;
            }
        }
        self.workspace.cursor = end;
        self.workspace.slots.truncate(base);
        if reorder
            && self.output.is_some()
            && !self.builder.exceeded()
            && let Some(object) = output
        {
            self.builder
                .order(object, fields)
                .map_err(JsonError::Output)?;
        }
        Ok(())
    }

    // Isolate each independently replaceable prefix. A conflicting spelling
    // cannot restore validity, but it can replace many findings with one.
    fn tentative_field(
        &mut self,
        parent: Location,
        field: &Field,
        index: usize,
        slot: usize,
        seen: bool,
        forbidden: bool,
    ) -> Result<Option<O::Value>, JsonError<O::Error>> {
        let ws = &mut self.workspace;
        let cursor = std::mem::take(&mut ws.cursor);
        let checkpoint = &mut ws.checkpoints[slot];
        std::mem::swap(&mut ws.issues, &mut checkpoint.issues);
        std::mem::swap(&mut ws.error_count, &mut checkpoint.count);
        let previous = checkpoint.conflict;
        let child = self.descend(
            parent,
            PathSegment::Field(field.name_id),
            Some(index as u32),
        )?;
        let result = if seen || forbidden {
            if previous.is_none() || forbidden {
                let code = if forbidden {
                    ErrorCode::ForbiddenName
                } else {
                    ErrorCode::DuplicateField
                };
                self.workspace.checkpoints[slot].conflict = Some(code);
                self.workspace.issues.clear();
                self.workspace.error_count = 1;
                self.discard_output();
                if self.workspace.can_retain() {
                    let mut issue = self.issue(child, code);
                    if !forbidden {
                        issue.extra_name = Some(CapturedName::new(self.decoded_key()?));
                    }
                    self.workspace.issues.push(issue);
                }
                self.clear_operands(child);
            }
            self.reader
                .skip_value(&mut self.workspace.reader, child.json_depth)?;
            None
        } else {
            self.scan_captured_field(&field.node, child)?
        };
        let ws = &mut self.workspace;
        let checkpoint = &mut ws.checkpoints[slot];
        std::mem::swap(&mut ws.issues, &mut checkpoint.issues);
        std::mem::swap(&mut ws.error_count, &mut checkpoint.count);
        ws.cursor = cursor;
        Ok(result)
    }

    fn clear_operands(&mut self, child: Location) {
        let Some(plan) = self.schema.predicates() else {
            return;
        };
        let path = &self.workspace.path[..usize::from(child.depth)];
        let (scope, operands, steps) =
            if let Some(item) = path.iter().position(|p| matches!(p, PathSegment::Index(_))) {
                let Some(scope) = plan.item(&path[..=item]) else {
                    return;
                };
                (scope, &mut self.workspace.item_operands, &path[item + 1..])
            } else {
                (plan.row(), &mut self.workspace.row_operands, path)
            };
        for (slot, reference) in scope.references().iter().enumerate() {
            if reference.steps.len() >= steps.len()
                && steps
                    .iter()
                    .zip(&reference.steps)
                    .all(|(part, step)| *part == PathSegment::Field(step.name))
            {
                operands[slot] = Captured::Unavailable;
            }
        }
    }

    fn scan_captured_field(
        &mut self,
        node: &Node,
        location: Location,
    ) -> Result<Option<O::Value>, JsonError<O::Error>> {
        let start = self.reader.cursor();
        let value = self.scan_field(node, location)?;
        if let Some(plan) = self.schema.predicates() {
            let Some((row, capture)) =
                plan.capture(&self.workspace.path[..usize::from(location.depth)])
            else {
                return Ok(value);
            };
            let operands = if row {
                &mut self.workspace.row_operands
            } else {
                &mut self.workspace.item_operands
            };
            let end = self.reader.cursor();
            let null = self.reader.source().get(start..end) == Some(b"null");
            match capture {
                Capture::Leaf {
                    slot,
                    leaf,
                    nullable,
                } => {
                    operands[*slot] = super::predicate::capture(
                        self.reader.source(),
                        (start, end),
                        self.schema,
                        self.coerce,
                        *leaf,
                        *nullable,
                    );
                }
                Capture::NullableStruct(slots) if null => {
                    for &slot in slots {
                        operands[slot] = Captured::Null;
                    }
                }
                Capture::NullableStruct(_) => {}
            }
        }
        Ok(value)
    }

    fn finish_predicates(
        &mut self,
        scope: &licanius_core::predicate::Scope,
        row: bool,
        location: Location,
        position: usize,
    ) -> Result<bool, JsonError<O::Error>> {
        let operands = if row {
            &self.workspace.row_operands
        } else {
            &self.workspace.item_operands
        };
        let mut findings = [(0, ErrorCode::PredicateFailed); 128];
        let mut count = 0;
        scope.evaluate(
            |op, a, b| {
                Ok::<_, JsonError<O::Error>>(super::predicate::compare(
                    self.reader.source(),
                    op,
                    operands[a],
                    operands[b],
                ))
            },
            |id, code| {
                findings[count] = (id, code);
                count += 1;
                Ok(())
            },
        )?;
        if count != 0 {
            self.workspace.error_count =
                checked_count_add(self.workspace.error_count, count as u64)
                    .ok_or(JsonError::CountOverflow)?;
            self.discard_output();
            if position < self.workspace.max_errors {
                let template = self.issue(location, findings[0].1);
                crate::reports::insert_scope_issues(
                    &mut self.workspace.issues,
                    position,
                    self.workspace.max_errors,
                    &template,
                    &findings[..count],
                );
                self.workspace.cursor =
                    (self.workspace.cursor + count).min(self.workspace.max_errors);
            }
        }
        Ok(count != 0)
    }

    #[inline(always)]
    fn scan_field(
        &mut self,
        node: &Node,
        location: Location,
    ) -> Result<Option<O::Value>, JsonError<O::Error>> {
        if self.reader.peek() == Some(b'"')
            && let Node::Nullable { inner, .. } = node
            && let Node::Scalar { index } = inner.as_ref()
            && self.json_fields.text_rule(*index) != JsonTextRule::General
        {
            // Preserve the checkpoints for both the nullability wrapper and its leaf.
            self.reader.checkpoint()?;
            self.reader.checkpoint()?;
            let nonempty = self.json_fields.text_rule(*index) == JsonTextRule::NonEmpty;
            if self.output.is_some() {
                if let Some(value) = self
                    .builder
                    .plain_text(*index, &mut self.reader, nonempty)
                    .map_err(JsonError::Output)?
                {
                    return Ok(Some(value));
                }
            } else if let Some(text) = self.reader.try_borrow_string() {
                if nonempty && text.is_empty() {
                    self.record(location, ErrorCode::MinLength)?;
                }
                return Ok(None);
            }
            return self.scan_scalar_fallback(*index, location, nonempty, true);
        }
        self.scan_node(node, location)
    }

    fn scan_scalar(
        &mut self,
        index: usize,
        json_text_rule: JsonTextRule,
        location: Location,
    ) -> Result<Option<O::Value>, JsonError<O::Error>> {
        let token = self.reader.peek();
        let plain_output =
            json_text_rule != JsonTextRule::General && self.output.is_some() && token == Some(b'"');
        let nonempty = json_text_rule == JsonTextRule::NonEmpty;
        if plain_output
            && let Some(text) = self
                .builder
                .plain_text(index, &mut self.reader, nonempty)
                .map_err(JsonError::Output)?
        {
            return Ok(Some(text));
        }
        self.scan_scalar_fallback(index, location, nonempty, plain_output)
    }

    fn scan_scalar_fallback(
        &mut self,
        index: usize,
        location: Location,
        nonempty: bool,
        tried_plain_string: bool,
    ) -> Result<Option<O::Value>, JsonError<O::Error>> {
        if tried_plain_string
            && self.output.is_some()
            && let Some(value) = self
                .reader
                .try_decode_terminal_escape(&mut self.workspace.reader.string_scratch, |bytes| {
                    self.builder.decoded_text(index, bytes)
                })
                .map_err(JsonError::Output)?
        {
            return Ok(Some(value));
        }
        let token = self.reader.peek();
        let field = self
            .schema
            .field(index)
            .ok_or(JsonError::Core(CoreError::Execution(
                "invalid nested JSON scalar reference",
            )))?;
        let primitive = field.spec().primitive;
        let exact = self.schema.exact_rules(index);
        match token {
            Some(b'"') => {
                let (text, invalid_unicode) = if !tried_plain_string
                    && let Some(text) = self.reader.try_borrow_string()
                {
                    (text, false)
                } else {
                    let parsed = self
                        .reader
                        .parse_string(&mut self.workspace.reader, false)?;
                    // This flag is only set for text leaves with no rule or
                    // a sole nonempty rule. The reader validated the bytes
                    // as it appended them. The cache or strict Python
                    // decoder can consume that scratch directly.
                    if tried_plain_string && parsed.invalid_unicode.is_none() {
                        let bytes = &self.workspace.reader.string_scratch;
                        if nonempty && bytes.is_empty() {
                            self.record(location, ErrorCode::MinLength)?;
                            return Ok(None);
                        }
                        if self.output.is_some() {
                            return self
                                .builder
                                .decoded_text(index, bytes)
                                .map_err(JsonError::Output);
                        }
                        return Ok(None);
                    }
                    let text = simdutf8::basic::from_utf8(&self.workspace.reader.string_scratch)
                        .map_err(|_| {
                            JsonError::Core(CoreError::Execution(
                                "invalid JSON reader text scratch",
                            ))
                        })?;
                    (text, parsed.invalid_unicode.is_some())
                };
                let leaf = if let Some(exact) = exact {
                    if !self.coerce
                        || !licanius_core::text_conversion::supports_rich(exact.layout())
                    {
                        Err(ErrorCode::TypeMismatch)
                    } else if invalid_unicode {
                        Err(ErrorCode::InvalidToken)
                    } else {
                        licanius_core::text_conversion::parse_host(text, exact)
                            .map(OutputValue::Rich)
                    }
                } else if nonempty && !invalid_unicode {
                    if text.is_empty() {
                        Err(ErrorCode::MinLength)
                    } else {
                        Ok(OutputValue::Text(text))
                    }
                } else {
                    parse_string_leaf(
                        field,
                        text,
                        invalid_unicode,
                        self.coerce,
                        &mut self.workspace.pattern,
                    )
                    .map_err(JsonError::Core)?
                };
                match leaf {
                    Ok(leaf) => self.box_leaf(index, leaf),
                    Err(code) => {
                        self.record(location, code)?;
                        Ok(None)
                    }
                }
            }
            Some(b't' | b'f') => {
                let value = self.reader.peek() == Some(b't');
                self.reader
                    .parse_literal(if value { b"true" } else { b"false" })?;
                if exact.is_some() || primitive != PrimitiveType::Bool {
                    self.record(location, ErrorCode::TypeMismatch)?;
                    return Ok(None);
                }
                self.store_scalar(field, ScalarValue::Boolean(value), location)
            }
            Some(b'-' | b'0'..=b'9') => {
                let prefix = self.reader.number_prefix();
                let slot = index % self.workspace.validated.len();
                if let Some(cached) = self.workspace.validated[slot]
                    && cached.index == index
                    && Some(cached.prefix) == prefix
                    && self.reader.advance_valid_number(cached.width)
                {
                    return self.box_leaf(0, OutputValue::Scalar(cached.value));
                }
                let start = self.reader.cursor();
                if exact.is_some() || !is_numeric_or_bool(primitive) {
                    self.reader.parse_number()?;
                    self.record(location, ErrorCode::TypeMismatch)?;
                    return Ok(None);
                }
                if matches!(
                    primitive,
                    PrimitiveType::UInt8
                        | PrimitiveType::UInt16
                        | PrimitiveType::UInt32
                        | PrimitiveType::UInt64
                ) && let Some(value) = self.reader.try_unsigned_integer()
                {
                    return self.store_scalar(field, ScalarValue::Unsigned(value), location);
                }
                let fast_value = match primitive {
                    PrimitiveType::Float64 => {
                        self.reader.try_short_decimal().map(ScalarValue::Float)
                    }
                    PrimitiveType::Int8
                    | PrimitiveType::Int16
                    | PrimitiveType::Int32
                    | PrimitiveType::Int64 => self
                        .reader
                        .try_single_digit_integer()
                        .map(ScalarValue::Signed),
                    _ => None,
                };
                if let Some(value) = fast_value {
                    // Include the proven delimiter in the prefix so a longer token
                    // with the same leading digits can never reuse this result.
                    let width = self.reader.cursor() - start;
                    let output = self.store_scalar(field, value, location)?;
                    if let Some(prefix) = prefix
                        && width < prefix.len()
                        && self.workspace.error_count == 0
                    {
                        self.workspace.validated[slot] = Some(ValidNumber {
                            index,
                            prefix,
                            width,
                            value,
                        });
                    }
                    return Ok(output);
                }
                let (token, kind) = self.reader.read_number()?;
                match parse_json_number(token, kind, primitive, self.coerce) {
                    Ok(value) => self.store_scalar(field, value, location),
                    Err(code) => {
                        self.record(location, code)?;
                        Ok(None)
                    }
                }
            }
            Some(b'{' | b'[') => {
                self.reader
                    .skip_value(&mut self.workspace.reader, location.json_depth)?;
                self.record(location, ErrorCode::TypeMismatch)?;
                Ok(None)
            }
            _ => Err(JsonError::Reader(self.reader.syntax_error())),
        }
    }

    #[inline(always)]
    fn store_scalar(
        &mut self,
        field: licanius_core::CompiledField<'_>,
        value: ScalarValue,
        location: Location,
    ) -> Result<Option<O::Value>, JsonError<O::Error>> {
        if let Some(code) = field.check_scalar(value) {
            self.record(location, code)?;
            return Ok(None);
        }
        self.box_leaf(0, OutputValue::Scalar(value))
    }

    #[inline(always)]
    fn box_leaf(
        &self,
        index: usize,
        leaf: OutputValue<'_>,
    ) -> Result<Option<O::Value>, JsonError<O::Error>> {
        self.output
            .as_ref()
            .map(|_| self.builder.leaf(index, leaf))
            .transpose()
            .map_err(JsonError::Output)
    }
}

fn parse_string_leaf<'a>(
    field: CompiledField<'_>,
    text: &'a str,
    invalid_unicode: bool,
    coerce: bool,
    pattern: &mut PatternScratch,
) -> Result<Result<OutputValue<'a>, ErrorCode>, CoreError> {
    let primitive = field.spec().primitive;
    if invalid_unicode {
        let code = if primitive.is_text() {
            ErrorCode::InvalidUnicode
        } else if coerce && is_numeric_or_bool(primitive) {
            ErrorCode::InvalidToken
        } else {
            ErrorCode::TypeMismatch
        };
        return Ok(Err(code));
    }
    if primitive.is_text() {
        if let Some(rules) = field.scalar_rules() {
            let char_count = text.chars().count();
            if let Some(code) = rules.check_text_prefix(text.chars(), char_count, text.len() as u64)
            {
                return Ok(Err(code));
            }
            if let Some(code) = rules.check_text_tail(text, pattern)? {
                return Ok(Err(code));
            }
        }
        return Ok(Ok(OutputValue::Text(text)));
    }
    if !coerce || !is_numeric_or_bool(primitive) {
        return Ok(Err(ErrorCode::TypeMismatch));
    }
    Ok(parse_text_value(text, primitive).and_then(|scalar| {
        field
            .check_scalar(scalar)
            .map_or(Ok(OutputValue::Scalar(scalar)), Err)
    }))
}
