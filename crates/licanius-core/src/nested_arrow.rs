//! Serial nested Arrow validation over imported, borrowed batches.
use std::mem::size_of;

pub use crate::collections::key_null as map_key_is_null;

use arrow_array::{Array, BooleanArray, RecordBatch, StructArray};

use crate::exact::{Component, ExactArrowView, Finding};
use crate::nested::{MAX_SCHEMA_DEPTH as PATH_CAPACITY, Node, Segment};
use crate::numeric::PreparedRule;
use crate::{
    CompiledSchema, CoreError, ErrorCode, FailureCounts, PatternScratch, PrimitiveType,
    ScalarValue, SchemaPlan, checked_count_add,
};

#[derive(Clone)]
pub struct Issue {
    pub row: u64,
    pub field_index: Option<u32>,
    pub rule: Option<u8>,
    pub code: ErrorCode,
    pub component: Option<Component>,
    path: [Segment; PATH_CAPACITY],
    path_len: u8,
}

pub struct Workspace {
    pub issues: Vec<Issue>,
    pub counts: Option<FailureCounts>,
    pattern: PatternScratch,
    predicate_operands: crate::predicate::arrow::Operands,
    pub rows_examined: u64,
    pub error_count: u64,
    max_errors: usize,
    pub capacity: WorkspaceEstimate,
    budget: usize,
    batch: WorkspaceEstimate,
    external: usize,
    peak: WorkspaceEstimate,
    peak_total: usize,
    active_scratch: usize,
    visit_limit: usize,
    remaining: usize,
    weight: usize,
}

#[derive(Clone, Copy)]
pub struct WorkspaceEstimate {
    pub required_bytes: usize,
    pub report_bytes: usize,
    pub sample_bytes: usize,
    pub path_bytes: usize,
    pub summary_bytes: usize,
    pub schema_bytes: usize,
    pub text_bytes: usize,
    pub predicate_bytes: usize,
}

pub fn estimate_workspace(
    schema: &CompiledSchema,
    root_fields: usize,
    schema_scratch: usize,
    cap: usize,
    summarize: bool,
) -> Result<WorkspaceEstimate, CoreError> {
    let summary = if summarize {
        FailureCounts::required_bytes(root_fields, true)?
    } else {
        0
    };
    let text = PatternScratch::required_bytes(schema.max_pattern_states()).ok_or(
        CoreError::InvalidOption("nested Arrow text workspace size overflow"),
    )?;
    WorkspaceEstimate::for_capacities(
        cap,
        cap,
        schema_scratch,
        summary,
        text,
        crate::exact::arithmetic_bytes(schema),
        predicate_bytes(schema)?,
    )
}

fn predicate_bytes(schema: &CompiledSchema) -> Result<usize, CoreError> {
    crate::predicate::arrow::Operands::required_bytes(schema)
        .and_then(|bytes| bytes.checked_add(crate::predicate::stack_bytes(schema)))
        .ok_or(CoreError::WorkspaceOverflow)
}

impl WorkspaceEstimate {
    fn for_capacities(
        issue_capacity: usize,
        schema_capacity: usize,
        schema_scratch: usize,
        summary_bytes: usize,
        text_bytes: usize,
        exact_arithmetic_bytes: usize,
        predicate_bytes: usize,
    ) -> Result<Self, CoreError> {
        let overflow = || CoreError::InvalidOption("nested Arrow workspace size overflow");
        let report_bytes = size_of::<Workspace>();
        let samples = issue_capacity
            .checked_mul(size_of::<Issue>())
            .ok_or_else(overflow)?;
        let path_unit = size_of::<[Segment; PATH_CAPACITY]>();
        let sampled_paths = issue_capacity.checked_mul(path_unit).ok_or_else(overflow)?;
        let path_bytes = sampled_paths.checked_add(path_unit).ok_or_else(overflow)?;
        let sample_bytes = samples.checked_sub(sampled_paths).ok_or_else(overflow)?;
        let schema_bytes = SchemaPlan::for_cap(schema_capacity)?
            .required_bytes
            .checked_add(schema_scratch)
            .ok_or_else(overflow)?;
        let required_bytes = [
            report_bytes,
            sample_bytes,
            path_bytes,
            summary_bytes,
            schema_bytes,
            text_bytes,
            exact_arithmetic_bytes,
            predicate_bytes,
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
        .ok_or_else(overflow)?;
        Ok(Self {
            required_bytes,
            report_bytes,
            sample_bytes,
            path_bytes,
            summary_bytes,
            schema_bytes,
            text_bytes,
            predicate_bytes,
        })
    }
}

impl Issue {
    pub fn path(&self) -> &[Segment] {
        &self.path[..usize::from(self.path_len)]
    }
}

impl Workspace {
    pub fn new(
        schema: &CompiledSchema,
        root_fields: usize,
        cap: usize,
        summarize: bool,
        memory_budget: usize,
        schema_capacity: usize,
        schema_scratch: usize,
    ) -> Result<Self, ScanError> {
        let mut issues = Vec::new();
        issues
            .try_reserve_exact(cap)
            .map_err(|_| ScanError::Allocation("could not reserve nested Arrow issue samples"))?;
        let counts = summarize
            .then(|| FailureCounts::try_new(root_fields, true))
            .transpose()
            .map_err(|error| match error {
                CoreError::Reservation(_) => {
                    ScanError::Allocation("could not reserve nested Arrow summary counters")
                }
                other => ScanError::Core(other),
            })?;
        let pattern =
            PatternScratch::try_new(schema.max_pattern_states()).map_err(ScanError::Core)?;
        let capacity = WorkspaceEstimate::for_capacities(
            issues.capacity(),
            schema_capacity,
            schema_scratch,
            counts.as_ref().map_or(0, FailureCounts::bytes),
            pattern.bytes(),
            crate::exact::arithmetic_bytes(schema),
            predicate_bytes(schema).map_err(ScanError::Core)?,
        )
        .map_err(ScanError::Core)?;
        if capacity.required_bytes > memory_budget {
            return Err(ScanError::Core(CoreError::MemoryBudget {
                required_bytes: capacity.required_bytes,
                budget_bytes: memory_budget,
            }));
        }
        Ok(Self {
            issues,
            counts,
            pattern,
            predicate_operands: crate::predicate::arrow::Operands::try_new(schema)
                .map_err(ScanError::Core)?,
            rows_examined: 0,
            error_count: 0,
            max_errors: cap,
            capacity,
            budget: memory_budget,
            batch: capacity,
            external: 0,
            peak: capacity,
            peak_total: capacity.required_bytes,
            active_scratch: 0,
            visit_limit: usize::MAX,
            remaining: usize::MAX,
            weight: 1,
        })
    }

    /// Start with the fixed plan, replacing schema scratch with live metadata
    /// if larger. External reservations (dataset or transport) are additive.
    pub fn begin_batch(&mut self, metadata: usize, external: usize) -> Result<(), CoreError> {
        self.batch = self.capacity;
        let extra = metadata.saturating_sub(self.batch.schema_bytes);
        self.batch.schema_bytes += extra;
        self.batch.required_bytes = self
            .batch
            .required_bytes
            .checked_add(extra)
            .ok_or(CoreError::WorkspaceOverflow)?;
        self.external = external;
        self.reserve_scratch(0)
    }

    fn reserve_scratch(&mut self, bytes: usize) -> Result<(), CoreError> {
        let scan = self
            .batch
            .required_bytes
            .checked_add(bytes)
            .ok_or(CoreError::WorkspaceOverflow)?;
        let total = scan
            .checked_add(self.external)
            .ok_or(CoreError::WorkspaceOverflow)?;
        if total > self.budget {
            return Err(CoreError::MemoryBudget {
                required_bytes: total,
                budget_bytes: self.budget,
            });
        }
        if total > self.peak_total {
            self.peak_total = total;
            self.peak = self.batch;
            self.peak.required_bytes = scan;
            self.peak.path_bytes += bytes;
        }
        self.active_scratch = bytes;
        Ok(())
    }

    /// Scan categories at the peak, excluding independently reported external bytes.
    pub fn peak_scan(&self) -> WorkspaceEstimate {
        self.peak
    }

    pub fn peak_total(&self) -> usize {
        self.peak_total
    }

    pub fn set_visit_limit(&mut self, root: &Node, limit: Option<usize>) {
        self.visit_limit = limit.unwrap_or_else(|| {
            if root.has_collections() {
                1 << 24
            } else {
                usize::MAX
            }
        });
        self.remaining = self.visit_limit;
    }
    fn debit(&mut self, n: usize) -> Result<(), ScanError> {
        self.remaining = self
            .remaining
            .checked_sub(
                n.checked_mul(self.weight)
                    .ok_or(ScanError::Visits(self.visit_limit))?,
            )
            .ok_or(ScanError::Visits(self.visit_limit))?;
        Ok(())
    }
    fn record(
        &mut self,
        row: u64,
        field_index: Option<u32>,
        finding: Finding,
        rule: Option<u8>,
        path: &[Segment; PATH_CAPACITY],
        path_len: usize,
    ) -> Result<(), ScanError> {
        self.error_count = checked_count_add(self.error_count, self.weight as u64).ok_or(
            ScanError::Count("nested Arrow validation error count overflow"),
        )?;
        if self.issues.len() < self.max_errors {
            self.issues.push(Issue {
                row,
                field_index,
                rule,
                code: finding.code,
                component: finding.component,
                path: *path,
                path_len: u8::try_from(path_len)
                    .map_err(|_| ScanError::Count("nested Arrow path depth overflow"))?,
            });
        }
        if let Some(counts) = &mut self.counts {
            counts
                .add(
                    field_index.map(|index| index as usize),
                    finding.code,
                    self.weight as u64,
                )
                .map_err(ScanError::Core)?;
        }
        Ok(())
    }
}

#[derive(Debug)]
pub enum ScanError {
    Allocation(&'static str),
    Storage(&'static str),
    Count(&'static str),
    Core(CoreError),
    Interrupted,
    Visits(usize),
}

pub fn check_physical(array: &dyn Array) -> Result<(), ScanError> {
    crate::collections::check(array)
}

pub fn scan_batch(
    batch: &RecordBatch,
    views: &crate::byte_views::ViewBuffers,
    schema: &CompiledSchema,
    root: &Node,
    workspace: &mut Workspace,
    check_signals: &mut dyn FnMut() -> bool,
) -> Result<(), ScanError> {
    if root.has_collections() {
        for column in batch.columns() {
            crate::collections::check(column.as_ref())?;
        }
    }
    let mut scan = BatchScan {
        views,
        schema,
        workspace,
        check_signals,
        visits: 0,
        row: 0,
        root_field: 0,
        path: [Segment::Empty; PATH_CAPACITY],
    };
    if schema.has_exact_rules() {
        scan.scan::<true>(batch, root)
    } else {
        scan.scan::<false>(batch, root)
    }
}

struct BatchScan<'a> {
    views: &'a crate::byte_views::ViewBuffers,
    schema: &'a CompiledSchema,
    workspace: &'a mut Workspace,
    check_signals: &'a mut dyn FnMut() -> bool,
    visits: usize,
    row: u64,
    root_field: u32,
    path: [Segment; PATH_CAPACITY],
}

// A plain struct carries only parent validity. Its children can still
// describe long constant intervals without any per-row storage.
fn repeatable(array: &dyn Array) -> bool {
    use arrow_schema::DataType;
    match array.data_type() {
        DataType::RunEndEncoded(..) | DataType::Null => true,
        DataType::Struct(_) => {
            array.null_count() == array.len()
                || (array.null_count() == 0
                    && array
                        .as_any()
                        .downcast_ref::<StructArray>()
                        .is_some_and(|s| s.columns().iter().all(|c| repeatable(c.as_ref()))))
        }
        _ => false,
    }
}

fn span_end(array: &dyn Array, index: usize) -> Result<usize, ScanError> {
    if let Some(s) = array.as_any().downcast_ref::<StructArray>() {
        let mut end = s.len();
        if s.null_count() == 0 {
            for child in s.columns() {
                end = end.min(span_end(child.as_ref(), index)?);
            }
        }
        return Ok(end);
    }
    if matches!(array.data_type(), arrow_schema::DataType::Null) {
        return Ok(array.len());
    }
    crate::collections::run(array, index)
        .map(|(_, _, end)| end)
        .ok_or(ScanError::Storage("invalid run"))
}

impl BatchScan<'_> {
    fn scan<const EXACT: bool>(
        &mut self,
        batch: &RecordBatch,
        root: &Node,
    ) -> Result<(), ScanError> {
        let Node::Struct { fields, .. } = root else {
            return Err(ScanError::Storage("invalid compiled Arrow record root"));
        };
        if fields.len() != batch.num_columns() {
            return Err(ScanError::Storage(
                "imported Arrow batch does not match its checked nested schema",
            ));
        }
        let mut index = 0;
        let weighted = batch.columns().iter().all(|a| repeatable(a.as_ref()));
        while index < batch.num_rows() {
            // Evaluate one representative of the intersection of all current
            // runs. Replay retained details in row order only up to the cap.
            let mut span = 1;
            if weighted {
                span = batch.num_rows() - index;
                for a in batch.columns() {
                    let end = span_end(a.as_ref(), index)?;
                    span = span.min(end - index);
                }
                if span == 0 {
                    return Err(ScanError::Storage("empty run"));
                }
            }
            self.workspace.weight = span;
            let first = self.workspace.issues.len();
            self.row = self.workspace.rows_examined;
            if let Some(plan) = self.schema.predicates() {
                self.predicates(plan.row(), batch.columns(), index, None, 0)?;
            }
            for (field_index, field) in fields.iter().enumerate() {
                self.root_field = field_index as u32;
                self.path[0] = Segment::Field(field.name_id);
                self.scan_node::<EXACT>(&field.node, batch.column(field_index).as_ref(), index, 1)?;
            }
            self.workspace.weight = 1;
            let per_row = self.workspace.issues.len() - first;
            if span > 1 && per_row > 0 {
                for delta in 1..span {
                    if self.workspace.issues.len() == self.workspace.max_errors {
                        break;
                    }
                    for j in first..first + per_row {
                        if self.workspace.issues.len() == self.workspace.max_errors {
                            break;
                        }
                        let mut detail = self.workspace.issues[j].clone();
                        detail.row = self
                            .row
                            .checked_add(delta as u64)
                            .ok_or(ScanError::Count("row overflow"))?;
                        self.workspace.issues.push(detail);
                    }
                }
            }
            index += span;
            self.workspace.rows_examined = self
                .row
                .checked_add(span as u64)
                .ok_or(ScanError::Count("nested Arrow row count overflow"))?;
        }
        Ok(())
    }

    fn record(&mut self, code: ErrorCode, depth: usize) -> Result<(), ScanError> {
        self.workspace.record(
            self.row,
            Some(self.root_field),
            code.into(),
            None,
            &self.path,
            depth,
        )
    }

    fn predicates(
        &mut self,
        scope: &crate::predicate::Scope,
        columns: &[arrow_array::ArrayRef],
        index: usize,
        field: Option<u32>,
        depth: usize,
    ) -> Result<(), ScanError> {
        let record = crate::predicate::arrow::Row {
            views: self.views,
            columns,
            schema: self.schema,
            index,
            mapped: &[],
        };
        let Workspace {
            predicate_operands, ..
        } = self.workspace;
        predicate_operands.reset(scope);
        let mut findings = [(0, ErrorCode::PredicateFailed); 128];
        let mut count = 0;
        scope.evaluate(
            |op, left, right| {
                record
                    .compare(predicate_operands, scope, op, left, right)
                    .map_err(ScanError::Core)
            },
            |id, code| {
                findings[count] = (id, code);
                count += 1;
                Ok(())
            },
        )?;
        for &(id, code) in &findings[..count] {
            self.workspace
                .record(self.row, field, code.into(), Some(id), &self.path, depth)?;
        }
        Ok(())
    }

    fn scan_node<const EXACT: bool>(
        &mut self,
        node: &Node,
        array: &dyn Array,
        index: usize,
        depth: usize,
    ) -> Result<(), ScanError> {
        self.visits += 1;
        if self.visits == 4096 {
            self.visits = 0;
            if !(self.check_signals)() {
                return Err(ScanError::Interrupted);
            }
        }
        if index >= array.len() {
            return Err(ScanError::Storage(
                "nested Arrow child does not cover a reachable parent value",
            ));
        }
        let (mut node, nullable, encoded, mut extension) = match node {
            Node::Nullable {
                inner,
                nullable,
                storage,
                extension,
            } => (
                inner.as_ref(),
                *nullable,
                !storage.is_empty(),
                extension.as_deref(),
            ),
            _ => (node, false, false, None),
        };
        // Storage was matched during schema validation. Plain list items
        // already have their physical index, including overlapping views.
        let (mut array, mut index) = if encoded {
            crate::collections::resolve(array, index)?
        } else {
            (array, index)
        };
        let mut depth = depth;
        while let Node::Struct {
            union: Some(layout),
            fields,
            ..
        } = node
        {
            if array.is_null(index) {
                break;
            }
            self.workspace.debit(1)?;
            let u = array
                .as_any()
                .downcast_ref::<arrow_array::UnionArray>()
                .ok_or(ScanError::Storage("expected union"))?;
            let id = u.type_id(index);
            let pos = layout
                .ids
                .iter()
                .position(|&v| v == id)
                .ok_or(ScanError::Storage("unknown union ID"))?;
            let field = &fields[pos];
            self.set_segment(depth, Segment::Field(field.name_id))?;
            depth += 1;
            index = u.value_offset(index);
            (array, index) = crate::collections::resolve(u.child(id).as_ref(), index)?;
            if index >= array.len() {
                return Err(ScanError::Storage("union offset outside child"));
            }
            let Node::Nullable {
                inner,
                extension: variant,
                ..
            } = field.node.as_ref()
            else {
                return Err(ScanError::Storage("missing variant wrapper"));
            };
            node = inner;
            extension = variant.as_deref();
        }
        if array.data_type() == &arrow_schema::DataType::Null || array.is_null(index) {
            return if nullable {
                Ok(())
            } else {
                self.record(ErrorCode::NullNotAllowed, depth)
            };
        }
        if let Some(ext) = extension {
            match ext.name.as_str() {
                "arrow.bool8" => {
                    if let Some(equal) = ext.equal {
                        let flag = primitive_value::<arrow_array::types::Int8Type, _>(
                            array,
                            index,
                            |v| v != 0,
                        )?;
                        if flag != equal {
                            self.record(ErrorCode::NotEqual, depth)?
                        }
                    }
                    return Ok(());
                }
                "arrow.json" => {
                    let bytes = crate::extensions::text(array, index, self.views)
                        .map_err(ScanError::Core)?;
                    if !crate::extensions::valid_json(bytes).map_err(ScanError::Core)? {
                        self.record(ErrorCode::InvalidJson, depth)?
                    }
                    return Ok(());
                }
                "arrow.variable_shape_tensor" => {
                    let Node::Struct { fields, .. } = node else {
                        return Err(ScanError::Storage("tensor storage must be a struct"));
                    };
                    let value = array
                        .as_any()
                        .downcast_ref::<StructArray>()
                        .ok_or(ScanError::Storage("invalid tensor storage"))?;
                    let data = value.column(0);
                    let shape = value.column(1);
                    let mut valid = data.is_valid(index) && shape.is_valid(index);
                    if shape.is_valid(index) {
                        let (dims, start, end) =
                            crate::collections::list_range(shape.as_ref(), index)?;
                        self.workspace.debit(end - start)?;
                        let dims = dims
                            .as_any()
                            .downcast_ref::<arrow_array::Int32Array>()
                            .ok_or(ScanError::Storage("invalid tensor dimensions"))?;
                        let mut product = Some(1i32);
                        for (i, j) in (start..end).enumerate() {
                            if dims.is_null(j) {
                                valid = false;
                                continue;
                            }
                            let d = dims.value(j);
                            valid &= d >= 0
                                && ext.uniform.get(i).copied().flatten().is_none_or(|n| n == d);
                            product = if d == 0 {
                                Some(0)
                            } else {
                                product.and_then(|n| n.checked_mul(d))
                            };
                        }
                        if data.is_valid(index) {
                            let (_, start, end) =
                                crate::collections::list_range(data.as_ref(), index)?;
                            valid &= product == i32::try_from(end - start).ok();
                        }
                    }
                    if !valid {
                        self.record(ErrorCode::InvalidTensorShape, depth)?
                    }
                    if data.is_valid(index) {
                        self.set_segment(depth, Segment::Field(fields[0].name_id))?;
                        self.scan_node::<EXACT>(&fields[0].node, data.as_ref(), index, depth + 1)?;
                    }
                    return Ok(());
                }
                _ => {}
            }
        }
        match node {
            Node::Struct { fields, .. } => {
                let value = array
                    .as_any()
                    .downcast_ref::<StructArray>()
                    .ok_or(ScanError::Storage("nested Arrow struct downcast failed"))?;
                if let Some(scope) = self
                    .schema
                    .predicates()
                    .and_then(|plan| plan.item(&self.path[..depth]))
                {
                    self.predicates(scope, value.columns(), index, Some(self.root_field), depth)?;
                }
                for (field_index, field) in fields.iter().enumerate() {
                    self.set_segment(depth, Segment::Field(field.name_id))?;
                    self.scan_node::<EXACT>(
                        &field.node,
                        value
                            .columns()
                            .get(field_index)
                            .ok_or(ScanError::Storage(
                                "nested Arrow struct does not match the compiled fields",
                            ))?
                            .as_ref(),
                        index,
                        depth + 1,
                    )?;
                }
            }
            Node::List {
                minimum,
                maximum,
                item,
                layout,
            } => {
                if let crate::nested::ListLayout::Map { unique, .. } = layout {
                    let map = array
                        .as_any()
                        .downcast_ref::<arrow_array::MapArray>()
                        .ok_or(ScanError::Storage("expected map"))?;
                    let offsets = map.value_offsets();
                    let start = offsets[index] as usize;
                    let length = offsets[index + 1] as usize - start;
                    self.length(length, *minimum, *maximum, depth)?;
                    let Node::Nullable { inner, .. } = item.as_ref() else {
                        return Err(ScanError::Storage("missing entries"));
                    };
                    let Node::Struct { fields, .. } = inner.as_ref() else {
                        return Err(ScanError::Storage("invalid entries"));
                    };
                    let base = self.workspace.active_scratch;
                    let flags = if *unique && length > 1 {
                        let required = length
                            .checked_mul(size_of::<u32>())
                            .and_then(|n| base.checked_add(n))
                            .ok_or(ScanError::Core(CoreError::WorkspaceOverflow))?;
                        self.workspace
                            .reserve_scratch(required)
                            .map_err(ScanError::Core)?;
                        crate::collections::duplicates(map.keys().as_ref(), start, length)?
                    } else {
                        Vec::new()
                    };
                    for i in 0..length {
                        self.set_segment(depth, Segment::Index(i))?;
                        for (j, f) in fields.iter().enumerate() {
                            self.set_segment(depth + 1, Segment::Field(f.name_id))?;
                            self.scan_node::<EXACT>(
                                &f.node,
                                map.entries().column(j).as_ref(),
                                start + i,
                                depth + 2,
                            )?;
                            if j == 0
                                && flags
                                    .get(i)
                                    .is_some_and(|n| n & crate::collections::DUP != 0)
                            {
                                self.record(ErrorCode::DuplicateKey, depth + 2)?;
                            }
                        }
                    }
                    self.workspace.active_scratch = base;
                } else {
                    let (child, start, end) = crate::collections::list_range(array, index)?;
                    self.length(end - start, *minimum, *maximum, depth)?;
                    for (i, child_index) in (start..end).enumerate() {
                        self.set_segment(depth, Segment::Index(i))?;
                        self.scan_node::<EXACT>(item, child.as_ref(), child_index, depth + 1)?;
                    }
                }
            }
            Node::Scalar {
                index: field_index, ..
            } => {
                if EXACT && let Some(exact) = self.schema.exact_rules(*field_index) {
                    let view = ExactArrowView::new(array, exact, false).map_err(ScanError::Core)?;
                    if let Some(finding) = view.check(index) {
                        self.workspace.record(
                            self.row,
                            Some(self.root_field),
                            finding,
                            None,
                            &self.path,
                            depth,
                        )?;
                    }
                } else if let Some(code) = scan_scalar(
                    self.schema,
                    *field_index,
                    array,
                    index,
                    &mut self.workspace.pattern,
                    self.views,
                )? {
                    self.record(code, depth)?;
                }
            }
            Node::Nullable { .. } => {
                return Err(ScanError::Storage("invalid compiled Arrow nullability"));
            }
        }
        Ok(())
    }

    fn length(
        &mut self,
        n: usize,
        min: Option<usize>,
        max: Option<usize>,
        depth: usize,
    ) -> Result<(), ScanError> {
        self.workspace.debit(n)?;
        if min.is_some_and(|m| n < m) {
            self.record(ErrorCode::MinLength, depth)?
        } else if max.is_some_and(|m| n > m) {
            self.record(ErrorCode::MaxLength, depth)?
        }
        Ok(())
    }

    fn set_segment(&mut self, depth: usize, segment: Segment) -> Result<(), ScanError> {
        let slot = self.path.get_mut(depth).ok_or(ScanError::Storage(
            "nested Arrow path exceeds the compiled depth limit",
        ))?;
        *slot = segment;
        Ok(())
    }
}

fn scan_scalar(
    schema: &CompiledSchema,
    field_index: usize,
    array: &dyn Array,
    index: usize,
    pattern: &mut PatternScratch,
    views: &crate::byte_views::ViewBuffers,
) -> Result<Option<ErrorCode>, ScanError> {
    let field = schema.field(field_index).ok_or(ScanError::Storage(
        "nested scalar points to an invalid compiled leaf",
    ))?;
    let primitive = field.spec().primitive;
    if primitive.uses_extended_kernel() {
        return crate::arrow_layout::ScalarView::new(array, primitive)
            .and_then(|view| view.extended_code(field, index, pattern, views.get(array)))
            .map_err(ScanError::Core);
    }
    // Most nested integer leaves only need their prepared inclusive range.
    // An additional scalar rule, such as membership, uses the shared checker.
    if primitive == PrimitiveType::Int64
        && field.scalar_rules().is_none()
        && let Some(PreparedRule::Int64(Some((lower, upper)))) =
            schema.prepared_rules().get(field_index)
    {
        let value =
            primitive_value::<arrow_array::types::Int64Type, _>(array, index, |value| value)?;
        return Ok(if value < *lower {
            Some(ErrorCode::LowerBound)
        } else if value > *upper {
            Some(ErrorCode::UpperBound)
        } else {
            None
        });
    }
    let scalar = match primitive {
        PrimitiveType::UInt8 => ScalarValue::Unsigned(primitive_value::<
            arrow_array::types::UInt8Type,
            _,
        >(array, index, |v| v as u64)?),
        PrimitiveType::UInt16 => ScalarValue::Unsigned(primitive_value::<
            arrow_array::types::UInt16Type,
            _,
        >(array, index, |v| v as u64)?),
        PrimitiveType::UInt32 => ScalarValue::Unsigned(primitive_value::<
            arrow_array::types::UInt32Type,
            _,
        >(array, index, |v| v as u64)?),
        PrimitiveType::UInt64 => ScalarValue::Unsigned(primitive_value::<
            arrow_array::types::UInt64Type,
            _,
        >(array, index, |v| v)?),
        PrimitiveType::Int8 => ScalarValue::Signed(primitive_value::<
            arrow_array::types::Int8Type,
            _,
        >(array, index, |v| v as i64)?),
        PrimitiveType::Int16 => ScalarValue::Signed(primitive_value::<
            arrow_array::types::Int16Type,
            _,
        >(array, index, |v| v as i64)?),
        PrimitiveType::Int32 => ScalarValue::Signed(primitive_value::<
            arrow_array::types::Int32Type,
            _,
        >(array, index, |v| v as i64)?),
        PrimitiveType::Int64 => ScalarValue::Signed(primitive_value::<
            arrow_array::types::Int64Type,
            _,
        >(array, index, |v| v)?),
        PrimitiveType::Float32 => ScalarValue::Float(primitive_value::<
            arrow_array::types::Float32Type,
            _,
        >(array, index, |v| v as f64)?),
        PrimitiveType::Float64 => ScalarValue::Float(primitive_value::<
            arrow_array::types::Float64Type,
            _,
        >(array, index, |v| v)?),
        PrimitiveType::Bool => {
            let values = array
                .as_any()
                .downcast_ref::<BooleanArray>()
                .ok_or(ScanError::Storage("Arrow Boolean array downcast failed"))?;
            ScalarValue::Boolean(values.value(index))
        }
        _ => {
            return Err(ScanError::Storage("unsupported nested Arrow scalar"));
        }
    };
    Ok(field.check_scalar(scalar))
}

fn primitive_value<A, T>(
    array: &dyn Array,
    index: usize,
    convert: impl FnOnce(A::Native) -> T,
) -> Result<T, ScanError>
where
    A: arrow_array::types::ArrowPrimitiveType,
{
    let values = array
        .as_any()
        .downcast_ref::<arrow_array::PrimitiveArray<A>>()
        .ok_or(ScanError::Storage(
            "nested Arrow primitive array downcast failed",
        ))?;
    Ok(convert(values.value(index)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::nested::{Field, NestedSchema};
    use crate::{FieldRules, FieldSpec};
    use arrow_array::Int64Array;
    use std::{collections::HashMap, sync::Arc};

    #[test]
    fn borrowed_batches_keep_global_rows_and_cap_the_detail_prefix()
    -> Result<(), Box<dyn std::error::Error>> {
        let schema = CompiledSchema::new(vec![FieldSpec {
            name: "value".into(),
            primitive: PrimitiveType::Int64,
            nullable: false,
            lower: None,
            upper: None,
            rules: FieldRules::default(),
        }])?;
        let root = Arc::new(Node::Struct {
            union: None,
            fields: vec![Field {
                name_id: 0,
                node: Arc::new(Node::Nullable {
                    extension: None,
                    storage: Default::default(),
                    nullable: false,
                    inner: Arc::new(Node::Scalar { index: 0 }),
                }),
            }],
            lookup: HashMap::from([("value".into(), 0)]),
            max_key_chars: 5,
        });
        let nested = NestedSchema::new(root, vec!["value".into()], &schema)?;
        assert_eq!(nested.max_active_slots(), 1);
        // The source declares nullable storage. Logical validation still
        // reports nulls under the non-nullable field.
        let batch = RecordBatch::try_from_iter([(
            "value",
            Arc::new(Int64Array::from(vec![Some(1), None])) as Arc<dyn Array>,
        )])?;
        let estimate = estimate_workspace(&schema, 1, 0, 1, true)?;
        let mut work = Workspace::new(&schema, 1, 1, true, estimate.required_bytes, 1, 0).unwrap();
        scan_batch(
            &batch,
            &Default::default(),
            &schema,
            nested.root(),
            &mut work,
            &mut || true,
        )
        .unwrap();
        scan_batch(
            &batch,
            &Default::default(),
            &schema,
            nested.root(),
            &mut work,
            &mut || true,
        )
        .unwrap();
        assert_eq!((work.rows_examined, work.error_count), (4, 2));
        assert_eq!(work.issues.len(), 1);
        assert_eq!(work.issues[0].row, 1);
        assert!(matches!(work.issues[0].path(), [Segment::Field(0)]));
        assert_eq!(
            work.counts.as_ref().unwrap().entries().collect::<Vec<_>>(),
            [(Some(0), ErrorCode::NullNotAllowed, 2)],
        );
        Ok(())
    }
}
