//! Prepared JSON matching and text fast paths indexed by logical field IDs.
use crate::row_engine as licanius_core;
use std::collections::TryReserveError;

use licanius_core::nested::{NestedSchema, Node};
use licanius_core::{CompiledSchema, ScalarValue};

use super::reader::{FieldPrefix, MAX_UNESCAPED_KEY_BYTES};

#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum JsonTextRule {
    General,
    Unconstrained,
    NonEmpty,
}

#[derive(Clone, Copy)]
pub(crate) struct JsonFieldPrefix {
    pub(super) bytes: FieldPrefix,
    pub(crate) kind: JsonPrefixValue,
}

#[derive(Clone, Copy)]
pub(crate) enum JsonPrefixValue {
    Object,
    Text { index: usize, nonempty: bool },
    Number { index: usize },
}

impl JsonFieldPrefix {
    fn compile(
        name: &str,
        node: &Node,
        rules: &[JsonTextRule],
        compiled: &CompiledSchema,
    ) -> Option<Self> {
        let Node::Nullable { inner, .. } = node else {
            return None;
        };
        let (kind, opener) = match inner.as_ref() {
            Node::Scalar { index } if rules[*index] != JsonTextRule::General => (
                JsonPrefixValue::Text {
                    index: *index,
                    nonempty: rules[*index] == JsonTextRule::NonEmpty,
                },
                b'"',
            ),
            Node::Scalar { index, .. } if compiled.exact_rules(*index).is_none() => {
                (JsonPrefixValue::Number { index: *index }, 0)
            }
            Node::Struct { .. } => (JsonPrefixValue::Object, b'{'),
            _ => return None,
        };
        let bytes = FieldPrefix::new(name, opener)?;
        Some(Self { bytes, kind })
    }
}

pub(crate) struct NestedJsonFields {
    fields: Vec<Option<JsonField>>,
    pub(super) policies: std::collections::HashMap<u32, Policy>,
    pub(super) checkpoints: Vec<bool>,
    text_rules: Vec<JsonTextRule>,
}

struct JsonField {
    plain_name: Option<String>,
    prefix: Option<JsonFieldPrefix>,
}

impl NestedJsonFields {
    pub(crate) fn new(
        nested: &NestedSchema,
        compiled: &CompiledSchema,
    ) -> Result<Self, TryReserveError> {
        let mut fields = Vec::new();
        fields.try_reserve_exact(nested.names().len())?;
        fields.resize_with(nested.names().len(), || None);
        let mut text_rules = Vec::new();
        text_rules.try_reserve_exact(compiled.fields().len())?;
        for field in compiled.compiled_fields() {
            text_rules.push(if field.spec().primitive.is_text() {
                match field.scalar_rules() {
                    None => JsonTextRule::Unconstrained,
                    Some(rules) if rules.is_only_minimum_one_char() => JsonTextRule::NonEmpty,
                    Some(_) => JsonTextRule::General,
                }
            } else {
                JsonTextRule::General
            });
        }
        let mut prepared = Self {
            fields,
            text_rules,
            policies: Default::default(),
            checkpoints: Vec::new(),
        };
        prepared.prepare(nested, nested.root(), compiled)?;
        Ok(prepared)
    }

    fn prepare(
        &mut self,
        nested: &NestedSchema,
        node: &Node,
        compiled: &CompiledSchema,
    ) -> Result<(), TryReserveError> {
        match node {
            Node::Struct { fields, .. } => {
                for field in fields {
                    let slot = &mut self.fields[field.name_id as usize];
                    if slot.is_none() {
                        let name = nested.name(field.name_id);
                        // Keep the name beside its matching metadata so a key match needs
                        // only this lookup. Names that require escapes use the decoder.
                        let (plain_name, prefix) =
                            if name.len() <= MAX_UNESCAPED_KEY_BYTES && unescaped_name(name) {
                                let mut plain_name = String::new();
                                plain_name.try_reserve_exact(name.len())?;
                                plain_name.push_str(name);
                                let prefix = JsonFieldPrefix::compile(
                                    name,
                                    &field.node,
                                    &self.text_rules,
                                    compiled,
                                );
                                (Some(plain_name), prefix)
                            } else {
                                (None, None)
                            };
                        *slot = Some(JsonField { plain_name, prefix });
                        self.prepare(nested, &field.node, compiled)?;
                    }
                }
            }
            Node::List { item, .. } => self.prepare(nested, item, compiled)?,
            Node::Nullable { inner, .. } => self.prepare(nested, inner, compiled)?,
            Node::Scalar { .. } => {}
        }
        Ok(())
    }

    pub(crate) fn heap_bytes(&self) -> usize {
        self.policies.capacity() * size_of::<(u32, Policy)>()
            + self.checkpoints.capacity() * size_of::<bool>()
            + self
                .policies
                .values()
                .map(|policy| {
                    policy.names.capacity() * size_of::<(String, (usize, bool))>()
                        + policy.excluded.capacity() * size_of::<(String, bool)>()
                        + policy
                            .names
                            .keys()
                            .chain(policy.excluded.keys())
                            .map(String::capacity)
                            .sum::<usize>()
                        + policy.tentative.capacity() * size_of::<Option<usize>>()
                })
                .sum::<usize>()
            + self.fields.capacity() * size_of::<Option<JsonField>>()
            + self.text_rules.capacity() * size_of::<JsonTextRule>()
            + self
                .fields
                .iter()
                .flatten()
                .filter_map(|field| field.plain_name.as_ref())
                .map(String::capacity)
                .sum::<usize>()
    }

    pub(super) fn plain_name(&self, id: u32) -> Option<&str> {
        self.fields[id as usize].as_ref()?.plain_name.as_deref()
    }

    pub(super) fn prefix(&self, id: u32) -> Option<&JsonFieldPrefix> {
        self.fields[id as usize].as_ref()?.prefix.as_ref()
    }

    pub(super) fn text_rule(&self, index: usize) -> JsonTextRule {
        self.text_rules[index]
    }
}
pub(super) enum OutputValue<'a> {
    Null,
    Text(&'a str),
    Scalar(ScalarValue),
    Rich(licanius_core::text_conversion::HostValue),
}

pub(super) fn unescaped_name(name: &str) -> bool {
    !name
        .bytes()
        .any(|byte| byte < 0x20 || matches!(byte, b'"' | b'\\'))
}

pub(crate) type Binding = (
    bool,
    Vec<(Vec<String>, Option<String>)>,
    Vec<(String, bool)>,
);

pub(super) struct Policy {
    pub ignore: bool,
    pub names: std::collections::HashMap<String, (usize, bool)>,
    pub excluded: std::collections::HashMap<String, bool>,
    pub tentative: Vec<Option<usize>>,
}

impl NestedJsonFields {
    pub(crate) fn bind(
        &mut self,
        tree: &NestedSchema,
        bindings: Vec<Binding>,
    ) -> Result<(), &'static str> {
        let mut entries = bindings.into_iter();
        self.bind_node(tree.root(), &mut entries)?;
        if entries.next().is_some() {
            return Err("unexpected JSON binding");
        }
        Ok(())
    }

    fn bind_node(
        &mut self,
        node: &Node,
        entries: &mut impl Iterator<Item = Binding>,
    ) -> Result<(), &'static str> {
        match node {
            Node::Struct { fields, .. } => {
                // IDs are unique per compiled declaration. Shared subtrees
                // cannot be active recursively, so their staging is reusable.
                let id = fields[0].name_id;
                if self.policies.contains_key(&id) {
                    return Ok(());
                }
                let (ignore, declarations, excluded) =
                    entries.next().ok_or("missing JSON binding")?;
                if declarations.len() != fields.len() {
                    return Err("invalid JSON binding width");
                }
                let mut names = std::collections::HashMap::new();
                let mut tentative = Vec::with_capacity(fields.len());
                for (index, (spellings, forbidden)) in declarations.into_iter().enumerate() {
                    let multi = spellings.len() > 1 || forbidden.is_some();
                    tentative.push(multi.then(|| {
                        let slot = self.checkpoints.len();
                        let scalar = matches!(fields[index].node.as_ref(), Node::Nullable { inner, .. } if matches!(inner.as_ref(), Node::Scalar { .. }));
                        self.checkpoints.push(scalar);
                        slot
                    }));
                    for spelling in spellings {
                        if names.insert(spelling, (index, false)).is_some() {
                            return Err("duplicate JSON binding");
                        }
                    }
                    if let Some(name) = forbidden
                        && names.insert(name, (index, true)).is_some()
                    {
                        return Err("duplicate forbidden JSON binding");
                    }
                }
                self.policies.insert(
                    id,
                    Policy {
                        ignore,
                        names,
                        excluded: excluded.into_iter().collect(),
                        tentative,
                    },
                );
                for field in fields {
                    self.bind_node(&field.node, entries)?;
                }
            }
            Node::List { item, .. } => self.bind_node(item, entries)?,
            Node::Nullable { inner, .. } => self.bind_node(inner, entries)?,
            Node::Scalar { .. } => {}
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::row_engine::nested::Field;
    use crate::row_engine::{FieldRules, FieldSpec, PrimitiveType};
    use std::{collections::HashMap, sync::Arc};

    #[test]
    fn caches_only_names_that_fit_a_quoted_key() -> Result<(), Box<dyn std::error::Error>> {
        let compiled = crate::row_engine::test_schema(vec![FieldSpec {
            name: "value".into(),
            primitive: PrimitiveType::Int64,
            nullable: false,
            lower: None,
            upper: None,
            rules: FieldRules::default(),
        }])?;
        let at_limit = "é".repeat(MAX_UNESCAPED_KEY_BYTES / 2);
        let over_limit = format!("{at_limit}x");
        let names = vec![at_limit, over_limit];
        let root = Arc::new(Node::Struct {
            union: None,
            fields: vec![
                Field {
                    name_id: 0,
                    node: Arc::new(Node::Scalar { index: 0 }),
                },
                Field {
                    name_id: 1,
                    node: Arc::new(Node::Scalar { index: 0 }),
                },
            ],
            lookup: HashMap::from([(names[0].clone(), 0), (names[1].clone(), 1)]),
            max_key_chars: MAX_UNESCAPED_KEY_BYTES / 2 + 1,
        });
        let nested = crate::row_engine::test_nested(root, names, &compiled)?;
        let prepared = NestedJsonFields::new(&nested, &compiled)?;
        assert_eq!(prepared.plain_name(0), Some(nested.name(0)));
        assert!(prepared.plain_name(1).is_none());
        Ok(())
    }
}
