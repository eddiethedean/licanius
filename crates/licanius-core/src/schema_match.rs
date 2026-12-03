//! Compare producer metadata to the declared schema using bounded diagnostics.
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
}

impl SchemaIssueCode {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::DuplicateField => "duplicate_field",
            Self::MissingField => "missing_field",
            Self::ExtraField => "extra_field",
            Self::FieldOrder => "field_order",
            Self::PhysicalType => "physical_type",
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

    fn check_type(
        &mut self,
        declaration_index: usize,
        field: &FieldSpec,
        storage: ArrowStorage,
        source_index: usize,
        actual: &Field,
    ) -> Result<(), CoreError> {
        if !matches_physical_type(field, storage, actual) {
            self.add(|| SchemaIssue {
                code: SchemaIssueCode::PhysicalType,
                name: BoundedText::new(&field.name),
                declaration_index: Some(declaration_index as u32),
                source_index: Some(source_index as u32),
                expected_type: Some(describe_storage(storage, field.primitive)),
                actual_type: Some(describe_type(actual.data_type(), has_extension(actual))),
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
) -> bool {
    if has_extension(actual) {
        return false;
    }
    let value = expected.primitive.arrow_type();
    match (storage, actual.data_type()) {
        (ArrowStorage::Flat, actual) => *actual == value,
        (ArrowStorage::Dictionary(key), DataType::Dictionary(keys, values)) => {
            **keys == key.arrow_type() && **values == value
        }
        (ArrowStorage::RunEndEncoded(end), DataType::RunEndEncoded(ends, values)) => {
            ends.name() == "run_ends"
                && *ends.data_type() == end.arrow_type()
                && values.name() == "values"
                && *values.data_type() == value
        }
        _ => false,
    }
}

pub fn compare_schema(
    expected: &CompiledSchema,
    actual: &Schema,
    max_errors: usize,
    mut issues: Vec<SchemaIssue>,
    budget: SchemaBudget,
) -> Result<SchemaReport, SchemaComparisonError> {
    check_record_root(actual.metadata().contains_key(EXTENSION_TYPE_NAME_KEY))?;
    let source = actual.fields();
    if issues.capacity() < max_errors {
        return Err(CoreError::Execution(
            "schema issue reservation is smaller than the requested cap",
        )
        .into());
    }
    if source.len() > u32::MAX as usize {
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
    let scratch_bytes = if source.len() == expected.fields().len()
        && source
            .iter()
            .zip(expected.fields())
            .all(|(actual, field)| actual.name() == &field.name)
    {
        for (index, (actual, field)) in source.iter().zip(expected.fields()).enumerate() {
            diagnostics.check_type(index, field, expected.arrow_storage(index), index, actual)?;
        }
        0
    } else {
        compare_schema_names(
            expected,
            source,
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
}

struct SourcePosition {
    index: usize,
    matches: SourceMatch,
}

#[derive(Clone, Copy)]
enum DeclarationMatch {
    Missing,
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

fn compare_schema_names(
    expected: &CompiledSchema,
    source: &[arrow_schema::FieldRef],
    diagnostics: &mut SchemaDiagnostics,
    report_bytes: usize,
    budget: SchemaBudget,
) -> Result<usize, SchemaComparisonError> {
    let field_count = expected.fields().len();
    let required = budget.required(
        report_bytes,
        name_workspace_bytes(source.len(), field_count)?,
    )?;
    let mut positions = Vec::new();
    positions
        .try_reserve_exact(source.len())
        .map_err(|_| budget.reservation_error(required))?;
    let mut declarations = Vec::new();
    declarations
        .try_reserve_exact(field_count)
        .map_err(|_| budget.reservation_error(required))?;
    let scratch_bytes = name_workspace_bytes(positions.capacity(), declarations.capacity())?;
    budget.required(report_bytes, scratch_bytes)?;

    positions.extend((0..source.len()).map(|index| SourcePosition {
        index,
        matches: SourceMatch::Extra,
    }));
    declarations.resize(field_count, DeclarationMatch::Missing);
    positions.sort_unstable_by_key(|pos| (source[pos.index].name(), pos.index));
    for same_name in positions.chunk_by_mut(|a, b| source[a.index].name() == source[b.index].name())
    {
        let (first, rest) = same_name.split_first_mut().expect("nonempty name group");
        let declared = expected.field_index(source[first.index].name());
        if rest.is_empty() {
            if let Some(index) = declared {
                first.matches = SourceMatch::Declared(index);
            }
        } else {
            first.matches = SourceMatch::FirstOfDuplicates;
            for pos in rest {
                pos.matches = SourceMatch::Duplicate;
            }
            if let Some(index) = declared {
                declarations[index] = DeclarationMatch::Repeated;
            }
        }
    }

    positions.sort_unstable_by_key(|pos| pos.index);
    let mut source_rank = 0;
    for pos in &positions {
        match pos.matches {
            SourceMatch::Duplicate => diagnostics.add(|| SchemaIssue {
                code: SchemaIssueCode::DuplicateField,
                name: BoundedText::new(source[pos.index].name()),
                declaration_index: None,
                source_index: Some(pos.index as u32),
                expected_type: None,
                actual_type: None,
            })?,
            SourceMatch::Declared(index) => {
                declarations[index] = DeclarationMatch::Unique {
                    source_index: pos.index,
                    source_rank,
                };
                source_rank += 1;
            }
            SourceMatch::Extra | SourceMatch::FirstOfDuplicates => {}
        }
    }

    for (declaration_index, matched) in declarations.iter().enumerate() {
        if matches!(matched, DeclarationMatch::Missing) {
            let field = &expected.fields()[declaration_index];
            diagnostics.add(|| SchemaIssue {
                code: SchemaIssueCode::MissingField,
                name: BoundedText::new(&field.name),
                declaration_index: Some(declaration_index as u32),
                source_index: None,
                expected_type: Some(describe_storage(
                    expected.arrow_storage(declaration_index),
                    field.primitive,
                )),
                actual_type: None,
            })?;
        }
    }
    for pos in &positions {
        if matches!(pos.matches, SourceMatch::Extra) {
            let field = &source[pos.index];
            diagnostics.add(|| SchemaIssue {
                code: SchemaIssueCode::ExtraField,
                name: BoundedText::new(field.name()),
                declaration_index: None,
                source_index: Some(pos.index as u32),
                expected_type: None,
                actual_type: Some(describe_type(field.data_type(), has_extension(field))),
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
                name: BoundedText::new(&expected.fields()[declaration_index].name),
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
                declaration_index,
                &expected.fields()[declaration_index],
                expected.arrow_storage(declaration_index),
                source_index,
                &source[source_index],
            )?;
        }
    }
    Ok(scratch_bytes)
}

fn describe_storage(storage: ArrowStorage, primitive: PrimitiveType) -> BoundedText<128> {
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

fn describe_type(data_type: &DataType, extension: bool) -> BoundedText<128> {
    let suffix = if extension { " (extension)" } else { "" };
    match data_type {
        DataType::Dictionary(key, value) => BoundedText::new(&format!(
            "Dictionary<{}, {}>{suffix}",
            data_type_name(key),
            data_type_name(value)
        )),
        DataType::RunEndEncoded(ends, values) => {
            let names = if ends.name() == "run_ends" && values.name() == "values" {
                ""
            } else {
                " (nonstandard child names)"
            };
            BoundedText::new(&format!(
                "RunEndEncoded<{}, {}>{names}{suffix}",
                data_type_name(ends.data_type()),
                data_type_name(values.data_type())
            ))
        }
        _ => BoundedText::new(data_type_name(data_type)),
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
        DataType::Float32 => "Float32",
        DataType::Float64 => "Float64",
        DataType::Null => "Null",
        DataType::Boolean => "Boolean",
        DataType::Float16 => "Float16",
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
