//! Schema declarations and checked preparation of fixed-width rules.
use arrow_schema::{DataType, Schema};
use std::sync::Arc;

use crate::exact::ExactRules;
use crate::numeric::{PreparedRule, check_scalar};
use crate::{ErrorCode, FieldRules, RULE_SCHEMA_BYTES, ScalarRuleDeclaration, ScalarRules};
use licanius_engine::ScalarType;
use licanius_engine::numeric::ScalarValue;
use licanius_engine::schema::{ScalarSchema, check_field_count};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PrimitiveType {
    UInt8,
    UInt16,
    UInt32,
    UInt64,
    Int8,
    Int16,
    Int32,
    Int64,
    Float32,
    Float64,
    Bool,
    Utf8,
    LargeUtf8,
    Binary,
    LargeBinary,
}

impl PrimitiveType {
    pub fn parse(value: &str) -> Result<Self, String> {
        ScalarType::parse(value).map(Self::from)
    }

    pub fn is_variable(self) -> bool {
        ScalarType::from(self).is_variable()
    }

    pub fn is_text(self) -> bool {
        ScalarType::from(self).is_text()
    }

    pub fn arrow_type(self) -> DataType {
        match self {
            Self::UInt8 => DataType::UInt8,
            Self::UInt16 => DataType::UInt16,
            Self::UInt32 => DataType::UInt32,
            Self::UInt64 => DataType::UInt64,
            Self::Int8 => DataType::Int8,
            Self::Int16 => DataType::Int16,
            Self::Int32 => DataType::Int32,
            Self::Int64 => DataType::Int64,
            Self::Float32 => DataType::Float32,
            Self::Float64 => DataType::Float64,
            Self::Bool => DataType::Boolean,
            Self::Utf8 => DataType::Utf8,
            Self::LargeUtf8 => DataType::LargeUtf8,
            Self::Binary => DataType::Binary,
            Self::LargeBinary => DataType::LargeBinary,
        }
    }
}

impl From<ScalarType> for PrimitiveType {
    #[inline]
    fn from(value: ScalarType) -> Self {
        match value {
            ScalarType::UInt8 => Self::UInt8,
            ScalarType::UInt16 => Self::UInt16,
            ScalarType::UInt32 => Self::UInt32,
            ScalarType::UInt64 => Self::UInt64,
            ScalarType::Int8 => Self::Int8,
            ScalarType::Int16 => Self::Int16,
            ScalarType::Int32 => Self::Int32,
            ScalarType::Int64 => Self::Int64,
            ScalarType::Float32 => Self::Float32,
            ScalarType::Float64 => Self::Float64,
            ScalarType::Bool => Self::Bool,
            ScalarType::Utf8 => Self::Utf8,
            ScalarType::LargeUtf8 => Self::LargeUtf8,
            ScalarType::Binary => Self::Binary,
            ScalarType::LargeBinary => Self::LargeBinary,
        }
    }
}

impl From<PrimitiveType> for ScalarType {
    #[inline]
    fn from(value: PrimitiveType) -> Self {
        match value {
            PrimitiveType::UInt8 => Self::UInt8,
            PrimitiveType::UInt16 => Self::UInt16,
            PrimitiveType::UInt32 => Self::UInt32,
            PrimitiveType::UInt64 => Self::UInt64,
            PrimitiveType::Int8 => Self::Int8,
            PrimitiveType::Int16 => Self::Int16,
            PrimitiveType::Int32 => Self::Int32,
            PrimitiveType::Int64 => Self::Int64,
            PrimitiveType::Float32 => Self::Float32,
            PrimitiveType::Float64 => Self::Float64,
            PrimitiveType::Bool => Self::Bool,
            PrimitiveType::Utf8 => Self::Utf8,
            PrimitiveType::LargeUtf8 => Self::LargeUtf8,
            PrimitiveType::Binary => Self::Binary,
            PrimitiveType::LargeBinary => Self::LargeBinary,
        }
    }
}

/// Physical Arrow storage for a field. Its constraints always use the scalar type.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub enum ArrowStorage {
    #[default]
    Flat,
    Dictionary(PrimitiveType),
    RunEndEncoded(PrimitiveType),
}

impl ArrowStorage {
    fn validate(self) -> Result<(), String> {
        use PrimitiveType::*;
        match self {
            Self::Flat
            | Self::Dictionary(Int8 | Int16 | Int32 | Int64 | UInt8 | UInt16 | UInt32 | UInt64)
            | Self::RunEndEncoded(Int16 | Int32 | Int64) => Ok(()),
            Self::Dictionary(_) => Err("dictionary keys require an integer type".into()),
            Self::RunEndEncoded(_) => Err("run ends require Int16, Int32 or Int64".into()),
        }
    }

    pub(crate) fn data_type(self, primitive: PrimitiveType) -> DataType {
        use arrow_schema::Field;
        let value = primitive.arrow_type();
        match self {
            Self::Flat => value,
            Self::Dictionary(key) => DataType::Dictionary(key.arrow_type().into(), value.into()),
            Self::RunEndEncoded(end) => DataType::RunEndEncoded(
                Field::new("run_ends", end.arrow_type(), false).into(),
                Field::new("values", value, true).into(),
            ),
        }
    }
}

pub type FieldSpec = licanius_engine::schema::FieldSpec<PrimitiveType>;

/// A field whose constraints have been checked by schema compilation.
#[derive(Clone, Copy)]
pub struct CompiledField<'a>(&'a FieldSpec, Option<&'a ScalarRules>);

impl<'a> CompiledField<'a> {
    pub fn spec(self) -> &'a FieldSpec {
        self.0
    }

    pub fn check_scalar(self, value: ScalarValue) -> Option<ErrorCode> {
        check_scalar(self.0, value).or_else(|| {
            self.1
                .and_then(|rules| rules.check_scalar_membership(value))
        })
    }

    pub fn scalar_rules(self) -> Option<&'a ScalarRules> {
        self.1
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct CompiledSchema {
    scalar: ScalarSchema<PrimitiveType, ScalarRules>,
    storage: Vec<ArrowStorage>,
    has_dictionary: bool,
    prepared_rules: Vec<PreparedRule>,
    prepared_scalar_bytes: usize,
    exact_rules: Vec<Option<Box<ExactRules>>>,
    predicates: Option<Box<crate::predicate::Plan>>,
    dataset: Option<Box<crate::dataset::Plan>>,
}

impl CompiledSchema {
    pub fn new(fields: Vec<FieldSpec>) -> Result<Self, String> {
        Self::with_arrow_storage(fields, Vec::new())
    }

    /// An empty storage vector declares flat storage for every field.
    pub fn with_arrow_storage(
        fields: Vec<FieldSpec>,
        storage: Vec<ArrowStorage>,
    ) -> Result<Self, String> {
        Self::with_scalar_rules(fields, storage, Vec::new())
    }

    /// Compile additional scalar rules using the same physical schema and bounds.
    /// An empty declaration vector applies the original fixed-width rules only.
    pub fn with_scalar_rules(
        fields: Vec<FieldSpec>,
        mut storage: Vec<ArrowStorage>,
        declarations: Vec<Option<ScalarRuleDeclaration>>,
    ) -> Result<Self, String> {
        check_field_count(fields.len())?;
        if !storage.is_empty() && storage.len() != fields.len() {
            return Err("Arrow storage count must match declared field count".into());
        }
        for (field, layout) in fields.iter().zip(&storage) {
            layout.validate()?;
            if field.primitive.is_variable() && *layout != ArrowStorage::Flat {
                return Err("variable-width value types require flat Arrow storage".into());
            }
        }
        let has_dictionary = storage
            .iter()
            .any(|s| matches!(s, ArrowStorage::Dictionary(_)));
        if storage.iter().all(|s| *s == ArrowStorage::Flat) {
            storage = Vec::new();
        }
        let scalar = ScalarSchema::prepare(fields, declarations)?;
        let prepared_scalar_bytes = scalar.prepared_scalar_bytes();
        let mut prepared_rules = Vec::new();
        prepared_rules
            .try_reserve_exact(scalar.fields().len())
            .map_err(|_| "could not reserve compiled Arrow rules".to_string())?;
        prepared_rules.extend(scalar.fields().iter().map(PreparedRule::compile));
        Ok(Self {
            scalar,
            storage,
            has_dictionary,
            prepared_rules,
            prepared_scalar_bytes,
            exact_rules: Vec::new(),
            predicates: None,
            dataset: None,
        })
    }

    pub fn set_predicates(&mut self, plan: crate::predicate::Plan) {
        self.predicates = Some(Box::new(plan));
    }

    pub fn predicates(&self) -> Option<&crate::predicate::Plan> {
        self.predicates.as_deref()
    }

    pub fn fields(&self) -> &[FieldSpec] {
        self.scalar.fields()
    }

    pub fn arrow_storage(&self, index: usize) -> ArrowStorage {
        self.storage.get(index).copied().unwrap_or_default()
    }

    pub fn has_dictionary(&self) -> bool {
        self.has_dictionary
    }

    pub fn field(&self, index: usize) -> Option<CompiledField<'_>> {
        self.scalar
            .fields()
            .get(index)
            .map(|field| CompiledField(field, self.scalar_rules(index)))
    }

    pub fn compiled_fields(&self) -> impl Iterator<Item = CompiledField<'_>> {
        self.scalar
            .fields()
            .iter()
            .enumerate()
            .map(|(index, field)| CompiledField(field, self.scalar_rules(index)))
    }

    pub fn scalar_rules(&self, index: usize) -> Option<&ScalarRules> {
        self.scalar.scalar_rules(index)
    }

    pub fn max_pattern_states(&self) -> usize {
        self.scalar.max_pattern_states()
    }

    pub fn max_staging_bytes(&self) -> usize {
        self.scalar.max_staging_bytes()
    }

    pub fn prepared_rules(&self) -> &[PreparedRule] {
        &self.prepared_rules
    }

    pub fn prepared_scalar_bytes(&self) -> usize {
        self.prepared_scalar_bytes
    }

    pub fn dataset(&self) -> Option<&crate::dataset::Plan> {
        self.dataset.as_deref()
    }

    pub fn set_dataset(&mut self, plan: crate::dataset::Plan) {
        self.dataset = Some(Box::new(plan));
    }

    pub fn field_index(&self, name: &str) -> Option<usize> {
        self.scalar.field_index(name)
    }

    /// Attach exact scalar plans to otherwise inert field slots. The existing
    /// public primitive constructor and FieldSpec layout stay independent.
    #[doc(hidden)]
    pub fn with_exact_rules(mut self, rules: Vec<Option<Box<ExactRules>>>) -> Result<Self, String> {
        if rules.len() != self.scalar.fields().len() {
            return Err("exact rule count must match declared field count".into());
        }
        let mut retained = self
            .prepared_scalar_bytes
            .checked_add(
                rules
                    .capacity()
                    .checked_mul(std::mem::size_of::<Option<Box<ExactRules>>>())
                    .ok_or("exact rule table size overflow")?,
            )
            .ok_or("exact rule table size overflow")?;
        for (index, rule) in rules.iter().enumerate() {
            let Some(rule) = rule else { continue };
            let field = &self.scalar.fields()[index];
            if field.primitive != PrimitiveType::Int32
                || field.lower.is_some()
                || field.upper.is_some()
                || field.rules != FieldRules::default()
                || self.scalar_rules(index).is_some()
                || self.arrow_storage(index) != ArrowStorage::Flat
            {
                return Err("exact scalar requires an unencoded, reserved field slot".into());
            }
            retained = retained
                .checked_add(std::mem::size_of::<ExactRules>() + rule.retained_bytes())
                .filter(|&bytes| bytes <= RULE_SCHEMA_BYTES)
                .ok_or("prepared rules exceed the schema size limit")?;
        }
        self.prepared_scalar_bytes = retained;
        self.exact_rules = rules;
        Ok(self)
    }

    #[doc(hidden)]
    pub fn exact_rules(&self, index: usize) -> Option<&ExactRules> {
        self.exact_rules.get(index).and_then(Option::as_deref)
    }

    #[doc(hidden)]
    pub fn has_exact_rules(&self) -> bool {
        !self.exact_rules.is_empty()
    }

    fn primitive_arrow_field(
        &self,
        index: usize,
        name: &str,
        nullable: bool,
    ) -> arrow_schema::Field {
        arrow_schema::Field::new(
            name,
            self.arrow_storage(index)
                .data_type(self.scalar.fields()[index].primitive),
            nullable,
        )
    }

    pub(crate) fn arrow_import_field(
        &self,
        index: usize,
        name: &str,
        nullable: bool,
    ) -> arrow_schema::Field {
        self.exact_rules(index).map_or_else(
            || self.primitive_arrow_field(index, name, nullable),
            |rule| rule.import_field(name, nullable),
        )
    }

    /// Arrow schema for the public primitive field declarations.
    pub fn arrow_schema(&self) -> Arc<Schema> {
        Arc::new(Schema::new(
            self.scalar
                .fields()
                .iter()
                .enumerate()
                .map(|(index, field)| {
                    self.primitive_arrow_field(index, &field.name, field.nullable)
                })
                .collect::<Vec<_>>(),
        ))
    }

    /// Layout for the C Data adapter, including the metadata on exact byte views.
    #[doc(hidden)]
    pub fn arrow_import_schema(&self) -> Arc<Schema> {
        Arc::new(Schema::new(
            self.scalar
                .fields()
                .iter()
                .enumerate()
                .map(|(index, field)| self.arrow_import_field(index, &field.name, field.nullable))
                .collect::<Vec<_>>(),
        ))
    }
}
