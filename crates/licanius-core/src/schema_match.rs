//! Compare producer metadata to the declared schema using bounded diagnostics.
use crate::exact::{ExactKind, ExactLayout};
use crate::execution::BatchLayout;
use arrow_schema::extension::EXTENSION_TYPE_NAME_KEY;
use arrow_schema::{DataType, Field, Schema};
use std::mem::size_of;

use crate::CoreError;
use crate::{
    ArrowStorage, BoundedText, CompiledSchema, FieldSpec, PrimitiveType, SchemaBudget, SchemaPlan,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SchemaIssueCode {
    DuplicateField,
    MissingField,
    ExtraField,
    FieldOrder,
    PhysicalType,
    ForbiddenName,
}

impl SchemaIssueCode {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::DuplicateField => "duplicate_field",
            Self::MissingField => "missing_field",
            Self::ExtraField => "extra_field",
            Self::FieldOrder => "field_order",
            Self::PhysicalType => "physical_type",
            Self::ForbiddenName => "forbidden_name",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SchemaIssue {
    pub code: SchemaIssueCode,
    pub name: BoundedText<256>,
    pub declaration_index: Option<u32>,
    pub source_index: Option<u32>,
    pub expected_type: Option<BoundedText<128>>,
    pub actual_type: Option<BoundedText<128>>,
}

pub const SCHEMA_ISSUE_BYTES: usize = size_of::<SchemaIssue>();

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SchemaReport {
    pub issue_count: u64,
    pub issues: Vec<SchemaIssue>,
    pub managed_bytes: usize,
    pub report_bytes: usize,
    pub sample_bytes: usize,
}

#[derive(Debug)]
pub enum SchemaComparisonError {
    Core(CoreError),
    MemoryBudget {
        required_bytes: usize,
        budget_bytes: usize,
    },
}

impl From<CoreError> for SchemaComparisonError {
    fn from(error: CoreError) -> Self {
        Self::Core(error)
    }
}

struct SchemaDiagnostics {
    count: u64,
    cap: usize,
    issues: Vec<SchemaIssue>,
}

impl SchemaDiagnostics {
    fn add(&mut self, issue: impl FnOnce() -> SchemaIssue) -> Result<(), CoreError> {
        self.count = self
            .count
            .checked_add(1)
            .ok_or(CoreError::CountOverflow("schema issue count overflow"))?;
        if self.issues.len() < self.cap {
            self.issues.push(issue());
        }
        Ok(())
    }

    fn full(&self) -> bool {
        self.issues.len() >= self.cap
    }

    fn add_count(&mut self, count: usize) -> Result<(), CoreError> {
        self.count = self
            .count
            .checked_add(count as u64)
            .ok_or(CoreError::CountOverflow("schema issue count overflow"))?;
        Ok(())
    }

    fn check_type<'a, F: SchemaFields<'a>>(
        &mut self,
        fields: &F,
        declaration_index: usize,
        source_index: usize,
        actual: F::Source,
    ) -> Result<(), CoreError> {
        if !fields.matches(declaration_index, actual)? {
            self.add(|| SchemaIssue {
                code: SchemaIssueCode::PhysicalType,
                name: BoundedText::new(fields.expected_name(declaration_index)),
                declaration_index: Some(declaration_index as u32),
                source_index: Some(source_index as u32),
                expected_type: Some(fields.describe_expected(declaration_index)),
                actual_type: Some(fields.describe_source(actual)),
            })?;
        }
        Ok(())
    }
}

fn has_extension(field: &Field) -> bool {
    field.metadata().contains_key(EXTENSION_TYPE_NAME_KEY)
        || matches!(field.data_type(), DataType::RunEndEncoded(ends, values)
            if ends.metadata().contains_key(EXTENSION_TYPE_NAME_KEY)
                || values.metadata().contains_key(EXTENSION_TYPE_NAME_KEY))
}

/// Validate the root extension marker while it is still visible to the caller.
pub fn check_record_root(has_extension: bool) -> Result<(), CoreError> {
    if has_extension {
        return Err(CoreError::BatchSchema(
            "Arrow record root may not be an extension type",
        ));
    }
    Ok(())
}

pub(crate) fn matches_physical_type(
    expected: &FieldSpec,
    storage: ArrowStorage,
    actual: &Field,
    layout: BatchLayout,
) -> bool {
    let primitive = match (layout, expected.primitive) {
        (BatchLayout::Imported, PrimitiveType::Utf8View | PrimitiveType::BinaryView) => {
            PrimitiveType::FixedSizeBinary(16)
        }
        (BatchLayout::Imported, PrimitiveType::Utf8) => PrimitiveType::Binary,
        (BatchLayout::Imported, PrimitiveType::LargeUtf8) => PrimitiveType::LargeBinary,
        (_, primitive) => primitive,
    };
    !actual
        .metadata()
        .contains_key(crate::exact::FORMAT_METADATA)
        && SourceField::from(actual).matches(primitive, storage)
}

/// A supported scalar or the diagnostic name of an unsupported physical type.
#[derive(Clone, Copy, PartialEq, Eq)]
#[doc(hidden)]
pub enum SourceType<'a> {
    Exact(ExactLayout<'a>),
    Scalar(PrimitiveType),
    Unsupported(&'static str),
}

impl SourceType<'_> {
    pub fn name(self) -> &'static str {
        match self {
            Self::Scalar(primitive) => data_type_name(&primitive.arrow_type()),
            Self::Unsupported(name) => name,
            Self::Exact(layout) => match layout.kind {
                ExactKind::Date32 => "Date32",
                ExactKind::Date64 => "Date64",
                ExactKind::Time32(_) => "Time32",
                ExactKind::Time64(_) => "Time64",
                ExactKind::Timestamp(_) => "Timestamp",
                ExactKind::Duration(_) => "Duration",
                ExactKind::Interval(_) => "Interval",
                ExactKind::Decimal { width: 4, .. } => "Decimal32",
                ExactKind::Decimal { width: 8, .. } => "Decimal64",
                ExactKind::Decimal { width: 16, .. } => "Decimal128",
                ExactKind::Decimal { .. } => "Decimal256",
            },
        }
    }
}

impl<'a> From<&'a DataType> for SourceType<'a> {
    fn from(data_type: &'a DataType) -> Self {
        use PrimitiveType::*;
        Self::Scalar(match data_type {
            DataType::UInt8 => UInt8,
            DataType::UInt16 => UInt16,
            DataType::UInt32 => UInt32,
            DataType::UInt64 => UInt64,
            DataType::Int8 => Int8,
            DataType::Int16 => Int16,
            DataType::Int32 => Int32,
            DataType::Int64 => Int64,
            DataType::Null => Null,
            DataType::Float16 => Float16,
            DataType::BinaryView => BinaryView,
            DataType::Utf8View => Utf8View,
            DataType::FixedSizeBinary(w) => FixedSizeBinary(*w),
            DataType::Float32 => Float32,
            DataType::Float64 => Float64,
            DataType::Boolean => Bool,
            DataType::Utf8 => Utf8,
            DataType::LargeUtf8 => LargeUtf8,
            DataType::Binary => Binary,
            DataType::LargeBinary => LargeBinary,
            _ => return Self::Unsupported(data_type_name(data_type)),
        })
    }
}

#[derive(Clone, Copy)]
#[doc(hidden)]
pub enum SourceLayout<'a> {
    Flat(SourceType<'a>),
    Dictionary(SourceType<'a>, SourceType<'a>),
    RunEndEncoded {
        ends: SourceType<'a>,
        values: SourceType<'a>,
        standard_names: bool,
    },
}

impl<'a> SourceLayout<'a> {
    pub fn as_child_type(self) -> SourceType<'a> {
        match self {
            Self::Flat(scalar) => scalar,
            Self::Dictionary(..) => SourceType::Unsupported("Dictionary"),
            Self::RunEndEncoded { .. } => SourceType::Unsupported("RunEndEncoded"),
        }
    }
}

/// Readable field metadata borrowed from the input schema for a comparison.
#[derive(Clone, Copy)]
#[doc(hidden)]
pub struct SourceField<'a> {
    pub name: &'a str,
    pub layout: SourceLayout<'a>,
    pub extension: bool,
}

impl<'a> From<&'a Field> for SourceField<'a> {
    fn from(field: &'a Field) -> Self {
        let layout = match field.data_type() {
            DataType::Dictionary(key, value) => {
                SourceLayout::Dictionary(key.as_ref().into(), value.as_ref().into())
            }
            DataType::RunEndEncoded(ends, values) => SourceLayout::RunEndEncoded {
                ends: ends.data_type().into(),
                values: values.data_type().into(),
                standard_names: ends.name() == "run_ends" && values.name() == "values",
            },
            ty => SourceLayout::Flat(ty.into()),
        };
        Self {
            name: field.name(),
            layout,
            extension: has_extension(field),
        }
    }
}

impl SourceField<'_> {
    fn matches(self, expected: PrimitiveType, storage: ArrowStorage) -> bool {
        if self.extension {
            return false;
        }
        let expected = SourceType::Scalar(expected);
        match (storage, self.layout) {
            (ArrowStorage::Flat, SourceLayout::Flat(value)) => value == expected,
            (ArrowStorage::Dictionary(key), SourceLayout::Dictionary(keys, value)) => {
                keys == SourceType::Scalar(key) && value == expected
            }
            (
                ArrowStorage::RunEndEncoded(end),
                SourceLayout::RunEndEncoded {
                    ends,
                    values,
                    standard_names,
                },
            ) => standard_names && ends == SourceType::Scalar(end) && values == expected,
            _ => false,
        }
    }

    fn describe_type(self, details: bool) -> BoundedText<128> {
        let suffix = if self.extension { " (extension)" } else { "" };
        match self.layout {
            SourceLayout::Flat(SourceType::Scalar(PrimitiveType::FixedSizeBinary(width))) => {
                BoundedText::from_display(format_args!("FixedSizeBinary({width}){suffix}"))
            }
            SourceLayout::Flat(SourceType::Exact(layout)) if details => {
                BoundedText::from_display(format_args!("{layout}{suffix}"))
            }
            SourceLayout::Flat(value) if self.extension => {
                BoundedText::new(&format!("{}{suffix}", value.name()))
            }
            SourceLayout::Flat(value) => BoundedText::new(value.name()),
            SourceLayout::Dictionary(key, value) => BoundedText::new(&format!(
                "Dictionary<{}, {}>{suffix}",
                key.name(),
                value.name()
            )),
            SourceLayout::RunEndEncoded {
                ends,
                values,
                standard_names,
            } => {
                let names = if standard_names {
                    ""
                } else {
                    " (nonstandard child names)"
                };
                BoundedText::new(&format!(
                    "RunEndEncoded<{}, {}>{names}{suffix}",
                    ends.name(),
                    values.name()
                ))
            }
        }
    }
}

pub fn compare_schema(
    expected: &CompiledSchema,
    actual: &Schema,
    max_errors: usize,
    issues: Vec<SchemaIssue>,
    budget: SchemaBudget,
) -> Result<SchemaReport, SchemaComparisonError> {
    check_record_root(actual.metadata().contains_key(EXTENSION_TYPE_NAME_KEY))?;
    let source = actual.fields();
    compare_schema_fields(
        expected,
        source.len(),
        |index| Ok(SourceField::from(source[index].as_ref())),
        max_errors,
        issues,
        budget,
    )
}

/// Compare field metadata without materializing Arrow fields or copying their names.
/// The caller checks the record root before exposing the fields.
#[doc(hidden)]
pub fn compare_schema_fields<'a>(
    expected: &CompiledSchema,
    source_len: usize,
    source_field: impl Fn(usize) -> Result<SourceField<'a>, CoreError>,
    max_errors: usize,
    issues: Vec<SchemaIssue>,
    budget: SchemaBudget,
) -> Result<SchemaReport, SchemaComparisonError> {
    compare_text_schema_fields(
        expected,
        source_len,
        source_field,
        max_errors,
        issues,
        budget,
        &[],
    )
}

#[doc(hidden)]
pub fn compare_text_schema_fields<'a>(
    expected: &CompiledSchema,
    source_len: usize,
    source_field: impl Fn(usize) -> Result<SourceField<'a>, CoreError>,
    max_errors: usize,
    issues: Vec<SchemaIssue>,
    budget: SchemaBudget,
    text: &[Option<PrimitiveType>],
) -> Result<SchemaReport, SchemaComparisonError> {
    compare_field_layouts(
        &FlatFields {
            expected,
            source_field,
            text,
        },
        source_len,
        max_errors,
        issues,
        budget,
    )
}

/// Metadata access for the shared ordered name and physical layout comparison.
#[doc(hidden)]
pub trait SchemaFields<'a> {
    type Source: Copy;

    fn expected_len(&self) -> usize;
    fn expected_name(&self, index: usize) -> &str;
    fn expected_index(&self, name: &str) -> Option<usize>;
    /// The declaration a rejected spelling names, such as a Python name hidden
    /// by an alias. Such a column is reported as `forbidden_name`.
    fn rejected_index(&self, _name: &str) -> Option<usize> {
        None
    }
    fn source(&self, index: usize) -> Result<Self::Source, CoreError>;
    fn source_name(&self, field: Self::Source) -> Result<&'a str, CoreError>;
    fn matches(&self, index: usize, field: Self::Source) -> Result<bool, CoreError>;
    fn describe_expected(&self, index: usize) -> BoundedText<128>;
    fn describe_source(&self, field: Self::Source) -> BoundedText<128>;
}

struct FlatFields<'a, F> {
    expected: &'a CompiledSchema,
    source_field: F,
    text: &'a [Option<PrimitiveType>],
}

impl<'a, F: Fn(usize) -> Result<SourceField<'a>, CoreError>> SchemaFields<'a>
    for FlatFields<'_, F>
{
    type Source = SourceField<'a>;

    fn expected_len(&self) -> usize {
        self.expected.fields().len()
    }

    fn expected_name(&self, index: usize) -> &str {
        &self.expected.fields()[index].name
    }

    fn expected_index(&self, name: &str) -> Option<usize> {
        self.expected.field_index(name)
    }

    fn rejected_index(&self, name: &str) -> Option<usize> {
        self.expected.rejected_index(name)
    }

    fn source(&self, index: usize) -> Result<Self::Source, CoreError> {
        (self.source_field)(index)
    }

    fn source_name(&self, field: Self::Source) -> Result<&'a str, CoreError> {
        Ok(field.name)
    }

    fn matches(&self, index: usize, field: Self::Source) -> Result<bool, CoreError> {
        if let Some(Some(text)) = self.text.get(index) {
            return Ok(field.matches(*text, ArrowStorage::Flat));
        }
        if let Some(rule) = self.expected.exact_rules(index) {
            return Ok(!field.extension
                && matches!(
                    field.layout, SourceLayout::Flat(SourceType::Exact(layout)) if layout == rule.layout()
                ));
        }
        Ok(field.matches(
            self.expected.fields()[index].primitive,
            self.expected.arrow_storage(index),
        ))
    }

    fn describe_expected(&self, index: usize) -> BoundedText<128> {
        if let Some(Some(text)) = self.text.get(index) {
            return describe_storage(ArrowStorage::Flat, *text);
        }
        if let Some(rule) = self.expected.exact_rules(index) {
            return BoundedText::from_display(rule.layout());
        }
        describe_storage(
            self.expected.arrow_storage(index),
            self.expected.fields()[index].primitive,
        )
    }

    fn describe_source(&self, field: Self::Source) -> BoundedText<128> {
        field.describe_type(self.expected.has_exact_rules())
    }
}

#[doc(hidden)]
pub fn compare_field_layouts<'a>(
    fields: &impl SchemaFields<'a>,
    source_len: usize,
    max_errors: usize,
    mut issues: Vec<SchemaIssue>,
    budget: SchemaBudget,
) -> Result<SchemaReport, SchemaComparisonError> {
    if issues.capacity() < max_errors {
        return Err(CoreError::Execution(
            "schema issue reservation is smaller than the requested cap",
        )
        .into());
    }
    if source_len > u32::MAX as usize {
        return Err(CoreError::Execution(
            "source field count exceeds the supported u32 index domain",
        )
        .into());
    }
    let plan = SchemaPlan::for_cap(issues.capacity())?;
    budget.required(plan.required_bytes, 0)?;
    issues.clear();
    let mut diagnostics = SchemaDiagnostics {
        count: 0,
        cap: max_errors,
        issues,
    };

    // Identical ordered names imply uniqueness and matching ranks. Type-only
    // mismatches use the same linear, allocation-free path for name matching.
    let mut ordered = source_len == fields.expected_len();
    if ordered {
        for index in 0..source_len {
            let actual = fields.source(index)?;
            if fields.source_name(actual)? != fields.expected_name(index) {
                ordered = false;
                break;
            }
            diagnostics.check_type(fields, index, index, actual)?;
        }
    }
    let scratch_bytes = if ordered {
        0
    } else {
        diagnostics.count = 0;
        diagnostics.issues.clear();
        compare_schema_names(
            fields,
            source_len,
            &mut diagnostics,
            plan.required_bytes,
            budget,
        )?
    };

    Ok(SchemaReport {
        issue_count: diagnostics.count,
        issues: diagnostics.issues,
        managed_bytes: plan
            .required_bytes
            .checked_add(scratch_bytes)
            .ok_or(CoreError::WorkspaceOverflow)?,
        report_bytes: plan.report_bytes,
        sample_bytes: plan.sample_bytes,
    })
}

#[derive(Clone, Copy)]
enum SourceMatch {
    Extra,
    FirstOfDuplicates,
    Duplicate,
    Declared(usize),
    /// A rejected spelling of the declaration, reported as forbidden_name.
    Rejected(usize),
}

struct SourcePosition<'a> {
    index: usize,
    matches: SourceMatch,
    name: &'a str,
}

#[derive(Clone, Copy)]
enum DeclarationMatch {
    Missing,
    /// Missing, but named by rejected spellings: their forbidden_name findings
    /// take the place of the missing finding, starting at source `first`.
    Rejected {
        first: usize,
        count: usize,
    },
    Repeated,
    Unique {
        source_index: usize,
        source_rank: usize,
    },
}

fn name_workspace_bytes(source: usize, declared: usize) -> Result<usize, CoreError> {
    source
        .checked_mul(size_of::<SourcePosition>())
        .and_then(|source_bytes| {
            let declaration_bytes = declared.checked_mul(size_of::<DeclarationMatch>())?;
            source_bytes.checked_add(declaration_bytes)
        })
        .ok_or(CoreError::WorkspaceOverflow)
}

fn forbidden_issue(pos: &SourcePosition<'_>, declaration_index: usize) -> SchemaIssue {
    SchemaIssue {
        code: SchemaIssueCode::ForbiddenName,
        name: BoundedText::new(pos.name),
        declaration_index: Some(declaration_index as u32),
        source_index: Some(pos.index as u32),
        expected_type: None,
        actual_type: None,
    }
}

fn compare_schema_names<'a>(
    fields: &impl SchemaFields<'a>,
    source_len: usize,
    diagnostics: &mut SchemaDiagnostics,
    report_bytes: usize,
    budget: SchemaBudget,
) -> Result<usize, SchemaComparisonError> {
    let field_count = fields.expected_len();
    let required = budget.required(report_bytes, name_workspace_bytes(source_len, field_count)?)?;
    let mut positions = Vec::new();
    positions
        .try_reserve_exact(source_len)
        .map_err(|_| budget.reservation_error(required))?;
    let mut declarations = Vec::new();
    declarations
        .try_reserve_exact(field_count)
        .map_err(|_| budget.reservation_error(required))?;
    let scratch_bytes = name_workspace_bytes(positions.capacity(), declarations.capacity())?;
    budget.required(report_bytes, scratch_bytes)?;

    for index in 0..source_len {
        positions.push(SourcePosition {
            index,
            matches: SourceMatch::Extra,
            name: fields.source_name(fields.source(index)?)?,
        });
    }
    declarations.resize(field_count, DeclarationMatch::Missing);
    positions.sort_unstable_by_key(|pos| (pos.name, pos.index));
    for same_name in positions.chunk_by_mut(|a, b| a.name == b.name) {
        let Some((first, rest)) = same_name.split_first_mut() else {
            continue;
        };
        let declared = fields.expected_index(first.name);
        if declared.is_none()
            && let Some(index) = fields.rejected_index(first.name)
        {
            // Every occurrence of a rejected spelling is reported by itself.
            first.matches = SourceMatch::Rejected(index);
            for pos in rest {
                pos.matches = SourceMatch::Rejected(index);
            }
            continue;
        }
        if rest.is_empty() {
            if let Some(index) = declared {
                first.matches = SourceMatch::Declared(index);
            }
        } else {
            for pos in rest {
                pos.matches = SourceMatch::Duplicate;
            }
            if let Some(index) = declared {
                first.matches = SourceMatch::FirstOfDuplicates;
                declarations[index] = DeclarationMatch::Repeated;
            }
        }
    }

    positions.sort_unstable_by_key(|pos| pos.index);
    let mut source_rank = 0;
    for pos in &positions {
        if let SourceMatch::Declared(index) = pos.matches {
            declarations[index] = DeclarationMatch::Unique {
                source_index: pos.index,
                source_rank,
            };
            source_rank += 1;
        }
    }
    // A rejected spelling of a declaration that is otherwise present leads,
    // in source order. One whose declaration is absent replaces its missing
    // finding below, so the count never depends on the retained sample.
    for pos in &positions {
        let SourceMatch::Rejected(index) = pos.matches else {
            continue;
        };
        match &mut declarations[index] {
            matched @ DeclarationMatch::Missing => {
                *matched = DeclarationMatch::Rejected {
                    first: pos.index,
                    count: 1,
                };
            }
            DeclarationMatch::Rejected { count, .. } => *count += 1,
            DeclarationMatch::Repeated | DeclarationMatch::Unique { .. } => {
                diagnostics.add(|| forbidden_issue(pos, index))?;
            }
        }
    }
    for pos in &positions {
        if matches!(pos.matches, SourceMatch::Duplicate) {
            diagnostics.add(|| SchemaIssue {
                code: SchemaIssueCode::DuplicateField,
                name: BoundedText::new(pos.name),
                declaration_index: None,
                source_index: Some(pos.index as u32),
                expected_type: None,
                actual_type: None,
            })?;
        }
    }

    for (declaration_index, matched) in declarations.iter().enumerate() {
        match *matched {
            DeclarationMatch::Missing => diagnostics.add(|| SchemaIssue {
                code: SchemaIssueCode::MissingField,
                name: BoundedText::new(fields.expected_name(declaration_index)),
                declaration_index: Some(declaration_index as u32),
                source_index: None,
                expected_type: Some(fields.describe_expected(declaration_index)),
                actual_type: None,
            })?,
            DeclarationMatch::Rejected { first, count } => {
                // Occurrences share one spelling; scan only while the sample
                // has room, and count the rest directly.
                let mut remaining = count;
                for pos in &positions[first..] {
                    if remaining == 0 || diagnostics.full() {
                        break;
                    }
                    if matches!(pos.matches, SourceMatch::Rejected(index) if index == declaration_index)
                    {
                        diagnostics.add(|| forbidden_issue(pos, declaration_index))?;
                        remaining -= 1;
                    }
                }
                diagnostics.add_count(remaining)?;
            }
            DeclarationMatch::Repeated | DeclarationMatch::Unique { .. } => {}
        }
    }
    for pos in &positions {
        if matches!(pos.matches, SourceMatch::Extra) {
            let field = fields.source(pos.index)?;
            diagnostics.add(|| SchemaIssue {
                code: SchemaIssueCode::ExtraField,
                name: BoundedText::new(pos.name),
                declaration_index: None,
                source_index: Some(pos.index as u32),
                expected_type: None,
                actual_type: Some(fields.describe_source(field)),
            })?;
        }
    }

    let mut expected_rank = 0;
    for (declaration_index, matched) in declarations.iter().enumerate() {
        let DeclarationMatch::Unique {
            source_index,
            source_rank,
        } = *matched
        else {
            continue;
        };
        if source_rank != expected_rank {
            diagnostics.add(|| SchemaIssue {
                code: SchemaIssueCode::FieldOrder,
                name: BoundedText::new(fields.expected_name(declaration_index)),
                declaration_index: Some(declaration_index as u32),
                source_index: Some(source_index as u32),
                expected_type: None,
                actual_type: None,
            })?;
        }
        expected_rank += 1;
    }

    for (declaration_index, matched) in declarations.iter().enumerate() {
        if let DeclarationMatch::Unique { source_index, .. } = *matched {
            diagnostics.check_type(
                fields,
                declaration_index,
                source_index,
                fields.source(source_index)?,
            )?;
        }
    }
    Ok(scratch_bytes)
}

fn describe_storage(storage: ArrowStorage, primitive: PrimitiveType) -> BoundedText<128> {
    if let PrimitiveType::FixedSizeBinary(width) = primitive {
        return BoundedText::from_display(format_args!("FixedSizeBinary({width})"));
    }
    let value = data_type_name(&primitive.arrow_type());
    match storage {
        ArrowStorage::Flat => BoundedText::new(value),
        ArrowStorage::Dictionary(key) => BoundedText::new(&format!(
            "Dictionary<{}, {value}>",
            data_type_name(&key.arrow_type())
        )),
        ArrowStorage::RunEndEncoded(ends) => BoundedText::new(&format!(
            "RunEndEncoded<{}, {value}>",
            data_type_name(&ends.arrow_type())
        )),
    }
}

fn data_type_name(data_type: &DataType) -> &'static str {
    match data_type {
        DataType::UInt8 => "UInt8",
        DataType::UInt16 => "UInt16",
        DataType::UInt32 => "UInt32",
        DataType::UInt64 => "UInt64",
        DataType::Int8 => "Int8",
        DataType::Int16 => "Int16",
        DataType::Int32 => "Int32",
        DataType::Int64 => "Int64",
        DataType::Null => "Null",
        DataType::Float16 => "Float16",
        DataType::BinaryView => "BinaryView",
        DataType::Utf8View => "Utf8View",
        DataType::FixedSizeBinary(_) => "FixedSizeBinary",
        DataType::Float32 => "Float32",
        DataType::Float64 => "Float64",
        DataType::Boolean => "Boolean",
        DataType::Utf8 => "Utf8",
        DataType::LargeUtf8 => "LargeUtf8",
        DataType::Binary => "Binary",
        DataType::LargeBinary => "LargeBinary",
        DataType::Date32 => "Date32",
        DataType::Date64 => "Date64",
        DataType::Timestamp(_, _) => "Timestamp",
        DataType::Time32(_) => "Time32",
        DataType::Time64(_) => "Time64",
        DataType::Duration(_) => "Duration",
        DataType::Decimal128(_, _) => "Decimal128",
        DataType::Decimal256(_, _) => "Decimal256",
        DataType::List(_) => "List",
        DataType::LargeList(_) => "LargeList",
        DataType::FixedSizeList(_, _) => "FixedSizeList",
        DataType::Struct(_) => "Struct",
        DataType::Map(_, _) => "Map",
        DataType::Dictionary(_, _) => "Dictionary",
        DataType::RunEndEncoded(_, _) => "RunEndEncoded",
        _ => "unsupported",
    }
}
