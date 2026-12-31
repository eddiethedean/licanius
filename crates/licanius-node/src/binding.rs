//! Bind source metadata to the same ordered declarations used by Python.
use std::{collections::HashSet, sync::Arc};

use arrow_array::{ArrayRef, RecordBatch, RecordBatchOptions, make_array};
use arrow_data::ArrayData;
use arrow_schema::{DataType, Field, Schema, extension::EXTENSION_TYPE_NAME_KEY};
use licanius_core::{
    BoundedText, CoreError, SchemaBudget, SchemaFields, SchemaIssue, SchemaIssueCode, SchemaPlan,
    SchemaReport, compare_field_layouts,
    exact::{ExactLayout, FORMAT_METADATA},
    nested::Node,
    reserve_schema_issues,
};

use crate::{
    Options,
    contract::{Contract, NameBinding},
    error::{Result, input, reserve},
};

pub struct Binding<'a> {
    metadata: std::cell::RefCell<licanius_core::extensions::MetadataBudget>,
    contract: &'a Contract,
    source: &'a [Arc<Field>],
    expected: Arc<Schema>,
    kept: Vec<usize>,
    ignored_duplicates: Vec<usize>,
    seen: HashSet<&'a str>,
    present: HashSet<usize>,
}

impl<'a> Binding<'a> {
    pub fn new(contract: &'a Contract, source: &'a [Arc<Field>]) -> Self {
        let expected = contract.nested.as_ref().map_or_else(
            || contract.schema.arrow_import_schema(),
            |tree| tree.arrow_import_schema(),
        );
        let mut binding = Self {
            metadata: Default::default(),
            contract,
            source,
            expected,
            kept: Vec::with_capacity(source.len()),
            ignored_duplicates: Vec::new(),
            seen: HashSet::with_capacity(source.len()),
            present: HashSet::with_capacity(source.len()),
        };
        for (index, field) in source.iter().enumerate() {
            let name = field.name().as_str();
            let decision = contract.bindings.aliases.get(name).copied().unwrap_or(
                if contract.bindings.ignore_extras {
                    NameBinding::Ignore
                } else {
                    NameBinding::Extra
                },
            );
            let repeated = !binding.seen.insert(name);
            if matches!(decision, NameBinding::Ignore) {
                if repeated {
                    binding.ignored_duplicates.push(index);
                }
                continue;
            }
            if let NameBinding::Active(index) = decision {
                binding.present.insert(index);
            }
            binding.kept.push(index);
        }
        binding
    }

    pub fn map_text(&mut self, sources: &[Option<licanius_core::PrimitiveType>]) {
        if sources.is_empty() {
            return;
        }
        let fields: Vec<_> = self
            .expected
            .fields()
            .iter()
            .zip(sources)
            .map(|(field, source)| match source {
                Some(kind) => Arc::new(Field::new(
                    field.name(),
                    kind.arrow_type(),
                    field.is_nullable(),
                )),
                None => Arc::clone(field),
            })
            .collect();
        self.expected = Arc::new(Schema::new(fields));
    }

    pub fn compare(
        &self,
        options: Options,
        scan_bytes: usize,
        metadata_bytes: usize,
    ) -> Result<SchemaReport> {
        let compare = |cap: usize| -> Result<SchemaReport> {
            let plan = SchemaPlan::for_cap(cap)?;
            let required = scan_bytes
                .checked_add(metadata_bytes)
                .and_then(|n| n.checked_add(plan.required_bytes))
                .ok_or(CoreError::WorkspaceOverflow)?;
            reserve(required, options.memory_budget)?;
            self.metadata.replace(Default::default());
            Ok(compare_field_layouts(
                self,
                self.kept.len(),
                cap,
                reserve_schema_issues(cap)?,
                SchemaBudget {
                    other_bytes: scan_bytes + metadata_bytes,
                    limit: options.memory_budget,
                },
            )?)
        };
        let mut report = compare(options.max_errors)?;
        if options.summarize && report.issue_count > report.issues.len() as u64 {
            let needed =
                usize::try_from(report.issue_count).map_err(|_| CoreError::WorkspaceOverflow)?;
            drop(report);
            report = compare(needed)?;
        }
        let mut ignored = self.ignored_duplicates.iter().peekable();
        let cap = if options.summarize {
            (report.issue_count as usize)
                .checked_add(ignored.len())
                .ok_or(CoreError::WorkspaceOverflow)?
        } else {
            options.max_errors
        };
        // Charge the extra output while the native schema prefix is live.
        let merge_bytes =
            SchemaPlan::for_cap(cap.min(report.issues.len() + ignored.len()))?.sample_bytes;
        reserve(
            scan_bytes
                .checked_add(metadata_bytes)
                .and_then(|n| n.checked_add(report.managed_bytes))
                .and_then(|n| n.checked_add(merge_bytes))
                .ok_or(CoreError::WorkspaceOverflow)?,
            options.memory_budget,
        )?;
        let mut merged = Vec::new();
        for mut issue in report.issues {
            let mapped = issue.source_index.map(|index| self.kept[index as usize]);
            let boundary = match issue.code {
                SchemaIssueCode::ForbiddenName
                    if issue
                        .declaration_index
                        .is_some_and(|field| self.present.contains(&(field as usize))) =>
                {
                    0
                }
                SchemaIssueCode::DuplicateField => mapped.unwrap_or(usize::MAX),
                _ => usize::MAX,
            };
            while merged.len() < cap && ignored.peek().is_some_and(|&&index| index < boundary) {
                merged.push(self.ignored_issue(*ignored.next().unwrap()));
            }
            if merged.len() == cap {
                break;
            }
            if let Some(index) = mapped {
                let name = self.source[index].name();
                if issue.code == SchemaIssueCode::DuplicateField
                    && self.source[..index]
                        .iter()
                        .all(|field| field.name() != name)
                    && let Some(NameBinding::Active(index)) =
                        self.contract.bindings.aliases.get(name)
                {
                    issue.declaration_index = Some(*index as u32);
                }
                issue.name = BoundedText::new(name);
            }
            issue.source_index = mapped.map(|index| index as u32);
            merged.push(issue);
        }
        for &index in ignored.take(cap - merged.len()) {
            merged.push(self.ignored_issue(index));
        }
        report.issue_count += self.ignored_duplicates.len() as u64;
        report.issues = merged;
        report.managed_bytes = report
            .managed_bytes
            .checked_add(merge_bytes)
            .ok_or(CoreError::WorkspaceOverflow)?;
        Ok(report)
    }

    fn ignored_issue(&self, index: usize) -> SchemaIssue {
        SchemaIssue {
            code: SchemaIssueCode::DuplicateField,
            name: BoundedText::new(self.source[index].name()),
            declaration_index: None,
            source_index: Some(index as u32),
            actual_type: None,
            expected_type: None,
        }
    }

    pub fn projection(&self) -> Option<&[usize]> {
        (self.kept.len() != self.source.len()).then_some(self.kept.as_slice())
    }

    pub fn project(&self, batch: &RecordBatch) -> Result<RecordBatch> {
        let mut fields = Vec::with_capacity(self.kept.len());
        let mut arrays = Vec::with_capacity(self.kept.len());
        // The IPC reader has already projected the source into kept order.
        for index in 0..self.kept.len() {
            let array = batch.column(index);
            let (field, needs_view) =
                imported_field(self.expected.field(index), batch.schema_ref().field(index));
            fields.push(field);
            arrays.push(if needs_view {
                byte_view(array, fields.last().unwrap().data_type())?
            } else {
                Arc::clone(array)
            });
        }
        RecordBatch::try_new_with_options(
            Arc::new(Schema::new(fields)),
            arrays,
            &RecordBatchOptions::new().with_row_count(Some(batch.num_rows())),
        )
        .map_err(|_| input("invalid projected IPC batch"))
    }
}

impl<'a> SchemaFields<'a> for Binding<'a> {
    type Source = &'a Field;

    fn expected_len(&self) -> usize {
        self.contract.bindings.fields.len()
    }
    fn expected_name(&self, index: usize) -> &str {
        &self.contract.bindings.fields[index].primary
    }
    fn expected_index(&self, name: &str) -> Option<usize> {
        match self.contract.bindings.aliases.get(name) {
            Some(NameBinding::Active(index)) => Some(*index),
            _ => None,
        }
    }
    fn rejected_index(&self, name: &str) -> Option<usize> {
        match self.contract.bindings.aliases.get(name) {
            Some(NameBinding::Forbidden(index)) => Some(*index),
            _ => None,
        }
    }
    fn source(&self, index: usize) -> std::result::Result<Self::Source, CoreError> {
        Ok(&self.source[self.kept[index]])
    }
    fn source_name(&self, field: Self::Source) -> std::result::Result<&'a str, CoreError> {
        Ok(match self.contract.bindings.aliases.get(field.name()) {
            Some(NameBinding::Active(index)) => &self.contract.bindings.fields[*index].primary,
            _ => field.name(),
        })
    }
    fn matches(&self, index: usize, field: Self::Source) -> std::result::Result<bool, CoreError> {
        let node = self
            .contract
            .nested
            .as_ref()
            .and_then(|tree| match tree.root() {
                Node::Struct { fields, .. } => Some(fields[index].node.as_ref()),
                _ => None,
            });
        if !extension_match(&self.metadata.borrow(), self.expected.field(index), field)? {
            return Ok(false);
        }
        Ok(matches(
            self.expected.field(index),
            field,
            node,
            &self.contract.physical_names,
        ))
    }
    fn describe_expected(&self, index: usize) -> BoundedText<128> {
        describe(self.expected.field(index))
    }
    fn describe_source(&self, field: Self::Source) -> BoundedText<128> {
        describe(field)
    }
}

fn describe(field: &Field) -> BoundedText<128> {
    if let Some(format) = field.metadata().get(FORMAT_METADATA)
        && let Ok(Some(layout)) = ExactLayout::parse(format)
    {
        return BoundedText::from_display(layout);
    }
    BoundedText::from_display(field.data_type())
}

fn extension_match(
    budget: &licanius_core::extensions::MetadataBudget,
    expected: &Field,
    actual: &Field,
) -> std::result::Result<bool, CoreError> {
    use licanius_core::extensions::{PAYLOAD, dictionary_value, level, timestamp};
    let at_level = level(actual) == 0;
    let get = |key: &str| {
        let text = actual.metadata().get(key).filter(|_| at_level)?;
        let invalid = if key == PAYLOAD {
            crate::buffers::INVALID_PAYLOAD
        } else {
            crate::buffers::INVALID_NAME
        };
        Some(if actual.metadata().contains_key(invalid) {
            &[0xff][..]
        } else {
            text.as_bytes()
        })
    };
    // A readable mismatch must not mask invalid or over-budget sibling metadata.
    let mut matched = budget.matches(expected, get(EXTENSION_TYPE_NAME_KEY), get(PAYLOAD))?;
    match (expected.data_type(), actual.data_type()) {
        (DataType::Dictionary(_, e), DataType::Dictionary(_, a)) => {
            matched &= extension_match(
                budget,
                &dictionary_value(expected, e),
                &dictionary_value(actual, a),
            )?;
        }
        (DataType::Struct(e), DataType::Struct(a)) => {
            for (e, a) in e.iter().zip(a) {
                matched &= !timestamp(expected) || !a.is_nullable();
                matched &= extension_match(budget, e, a)?;
            }
        }
        (DataType::Union(e, _), DataType::Union(a, _)) => {
            for ((_, e), (_, a)) in e.iter().zip(a.iter()) {
                matched &= extension_match(budget, e, a)?;
            }
        }
        (DataType::RunEndEncoded(e, v), DataType::RunEndEncoded(a, w)) => {
            matched &= extension_match(budget, e, a)?;
            matched &= extension_match(budget, v, w)?;
        }
        (DataType::List(e), DataType::List(a))
        | (DataType::LargeList(e), DataType::LargeList(a))
        | (DataType::ListView(e), DataType::ListView(a))
        | (DataType::LargeListView(e), DataType::LargeListView(a))
        | (DataType::Map(e, _), DataType::Map(a, _))
        | (DataType::FixedSizeList(e, _), DataType::FixedSizeList(a, _)) => {
            matched &= extension_match(budget, e, a)?;
        }
        _ => {}
    }
    Ok(matched)
}

fn matches(expected: &Field, actual: &Field, node: Option<&Node>, names: &[String]) -> bool {
    if let Some(format) = expected.metadata().get(FORMAT_METADATA) {
        return actual.metadata().get(FORMAT_METADATA) == Some(format)
            && expected.data_type() == actual.data_type();
    }
    if actual.metadata().contains_key(FORMAT_METADATA) {
        return false;
    }
    let node = node.map(|node| match node {
        Node::Nullable { inner, .. } => inner.as_ref(),
        _ => node,
    });
    match (expected.data_type(), actual.data_type(), node) {
        (
            DataType::Struct(expected),
            DataType::Struct(actual),
            Some(Node::Struct { fields, .. }),
        ) => {
            expected.len() == actual.len()
                && expected
                    .iter()
                    .zip(actual)
                    .zip(fields)
                    .all(|((expected, actual), field)| {
                        actual.name() == &names[field.name_id as usize]
                            && matches(expected, actual, Some(&field.node), names)
                    })
        }
        (DataType::Union(a, x), DataType::Union(b, y), Some(Node::Struct { fields, .. })) => {
            x == y
                && a.len() == b.len()
                && a.iter()
                    .zip(b.iter())
                    .zip(fields)
                    .all(|(((id, e), (other, a)), f)| {
                        id == other && e.name() == a.name() && matches(e, a, Some(&f.node), names)
                    })
        }
        (DataType::Map(a, x), DataType::Map(b, y), Some(Node::List { item, .. })) => {
            let (DataType::Struct(e), DataType::Struct(a), Node::Nullable { inner, .. }) =
                (a.data_type(), b.data_type(), item.as_ref())
            else {
                return false;
            };
            let Node::Struct { fields, .. } = inner.as_ref() else {
                return false;
            };
            x == y
                && a.len() == 2
                && e.iter()
                    .zip(a)
                    .zip(fields)
                    .all(|((e, a), f)| matches(e, a, Some(&f.node), names))
        }
        (
            DataType::FixedSizeList(e, x),
            DataType::FixedSizeList(a, y),
            Some(Node::List { item, .. }),
        ) => x == y && matches(e, a, Some(item), names),
        (
            DataType::LargeList(expected),
            DataType::LargeList(actual),
            Some(Node::List { item, .. }),
        )
        | (
            DataType::ListView(expected),
            DataType::ListView(actual),
            Some(Node::List { item, .. }),
        )
        | (
            DataType::LargeListView(expected),
            DataType::LargeListView(actual),
            Some(Node::List { item, .. }),
        )
        | (DataType::List(expected), DataType::List(actual), Some(Node::List { item, .. })) => {
            matches(expected, actual, Some(item), names)
        }
        (
            DataType::RunEndEncoded(expected_ends, expected_values),
            DataType::RunEndEncoded(ends, values),
            _,
        ) => {
            ends.name() == "run_ends"
                && values.name() == "values"
                && matches(expected_ends, ends, None, names)
                && matches(expected_values, values, node, names)
        }
        (DataType::Dictionary(k, v), DataType::Dictionary(other, actual), _) => {
            k == other
                && matches(
                    &Field::new("", v.as_ref().clone(), true),
                    &Field::new("", actual.as_ref().clone(), true),
                    node,
                    names,
                )
        }
        (expected, actual, _) => expected == actual,
    }
}

fn imported_field(expected: &Field, actual: &Field) -> (Field, bool) {
    let (kind, changed) = match (expected.data_type(), actual.data_type()) {
        (_, DataType::Utf8) => (DataType::Binary, true),
        (_, DataType::LargeUtf8) => (DataType::LargeBinary, true),
        (DataType::Union(e, _), DataType::Union(a, mode)) => {
            let children = e
                .iter()
                .zip(a.iter())
                .map(|((id, e), (_, a))| (id, Arc::new(imported_field(e, a).0)))
                .collect();
            (DataType::Union(children, *mode), false)
        }
        (DataType::Map(e, _), DataType::Map(a, s)) => {
            (DataType::Map(Arc::new(imported_field(e, a).0), *s), false)
        }
        (DataType::FixedSizeList(e, _), DataType::FixedSizeList(a, w)) => (
            DataType::FixedSizeList(Arc::new(imported_field(e, a).0), *w),
            false,
        ),
        (DataType::LargeList(e), DataType::LargeList(a)) => {
            (DataType::LargeList(Arc::new(imported_field(e, a).0)), false)
        }
        (DataType::ListView(e), DataType::ListView(a)) => {
            (DataType::ListView(Arc::new(imported_field(e, a).0)), false)
        }
        (DataType::LargeListView(e), DataType::LargeListView(a)) => (
            DataType::LargeListView(Arc::new(imported_field(e, a).0)),
            false,
        ),
        (DataType::List(expected), DataType::List(actual)) => {
            let (field, changed) = imported_field(expected, actual);
            (
                DataType::List(Arc::new(field)),
                changed || expected.name() != actual.name(),
            )
        }
        (DataType::Struct(expected), DataType::Struct(actual)) => {
            let mut changed = false;
            let fields = expected
                .iter()
                .zip(actual)
                .map(|(expected, actual)| {
                    let (field, child_changed) = imported_field(expected, actual);
                    changed |= child_changed || expected.name() != actual.name();
                    field
                })
                .collect::<Vec<_>>();
            (DataType::Struct(fields.into()), changed)
        }
        (_, kind) => (kind.clone(), false),
    };
    let changed = changed || &kind != actual.data_type();
    (
        actual
            .clone()
            .with_name(expected.name())
            .with_data_type(kind),
        changed,
    )
}

pub fn byte_view(array: &ArrayRef, kind: &DataType) -> Result<ArrayRef> {
    fn retype(data: ArrayData, kind: &DataType) -> Result<ArrayData> {
        let children = match kind {
            DataType::Union(fields, _) => data
                .child_data()
                .iter()
                .zip(fields.iter())
                .map(|(d, (_, f))| retype(d.clone(), f.data_type()))
                .collect::<Result<_>>()?,
            DataType::Map(field, _)
            | DataType::LargeList(field)
            | DataType::ListView(field)
            | DataType::LargeListView(field)
            | DataType::FixedSizeList(field, _)
            | DataType::List(field) => {
                vec![retype(data.child_data()[0].clone(), field.data_type())?]
            }
            DataType::Struct(fields) => data
                .child_data()
                .iter()
                .zip(fields)
                .map(|(data, field)| retype(data.clone(), field.data_type()))
                .collect::<Result<_>>()?,
            _ => data.child_data().to_vec(),
        };
        data.into_builder()
            .data_type(kind.clone())
            .child_data(children)
            .build()
            .map_err(|_| input("invalid IPC byte view"))
    }
    Ok(make_array(retype(array.to_data(), kind)?))
}
