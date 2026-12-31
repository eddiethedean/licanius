//! Prepared scalar and predicate rules for record and document traversal.
use licanius_engine::{
    PreparedRule,
    exact_rules::{ARITHMETIC_BYTES, ExactRules},
    nested::{Field, LogicalSchema, Node},
    predicate::Plan,
    scalar_rules::ScalarRules,
    schema::{CompiledField, FieldSpec, ScalarSchema},
};
use std::{collections::HashSet, sync::Arc};

use crate::declarations::Storage;

pub struct HostSchema {
    pub report_capacities: crate::wire::CapacityCache,
    rejected: Vec<(String, usize)>,
    scalar: ScalarSchema,
    storage: Vec<Storage>,
    exact: Vec<Option<Box<ExactRules>>>,
    nested: Option<LogicalSchema>,
    predicates: Option<Plan>,
}

pub type HostField<'a> = CompiledField<'a>;

impl HostSchema {
    pub fn new(
        scalar: ScalarSchema,
        storage: Vec<Storage>,
        exact: Vec<Option<Box<ExactRules>>>,
        nested: Option<LogicalSchema>,
        predicates: Option<Plan>,
    ) -> Self {
        Self {
            report_capacities: Default::default(),
            rejected: Vec::new(),
            scalar,
            storage,
            exact,
            nested,
            predicates,
        }
    }

    /// Compile rejected Python spellings once. Only unmatched keys need
    /// this lookup, and no caller-owned strings are retained.
    pub fn set_rejected_names(
        &mut self,
        mut names: Vec<(String, usize)>,
    ) -> Result<(), &'static str> {
        names.sort_unstable();
        if names
            .iter()
            .any(|(name, index)| *index >= self.fields().len() || self.field_index(name).is_some())
            || names.windows(2).any(|pair| pair[0].0 == pair[1].0)
        {
            return Err("invalid rejected field name");
        }
        self.rejected = names;
        Ok(())
    }

    pub fn rejected_index(&self, key: &str) -> Option<usize> {
        self.rejected
            .binary_search_by(|(name, _)| name.as_str().cmp(key))
            .ok()
            .map(|index| self.rejected[index].1)
    }

    pub fn rejected_names(&self) -> &[(String, usize)] {
        &self.rejected
    }

    pub fn fields(&self) -> &[FieldSpec] {
        self.scalar.fields()
    }

    pub fn field(&self, index: usize) -> Option<HostField<'_>> {
        self.scalar.field(index)
    }

    pub fn field_index(&self, name: &str) -> Option<usize> {
        self.scalar.field_index(name)
    }

    pub fn compiled_fields(&self) -> impl Iterator<Item = HostField<'_>> {
        self.scalar.compiled_fields()
    }

    pub fn scalar_rules(&self, index: usize) -> Option<&ScalarRules> {
        self.scalar.scalar_rules(index)
    }

    pub fn prepared_rules(&self) -> impl Iterator<Item = PreparedRule> {
        self.fields().iter().map(PreparedRule::compile)
    }

    pub fn prepared_scalar_bytes(&self) -> usize {
        self.scalar.prepared_scalar_bytes()
    }

    pub fn retained_scalar_rule_bytes(&self) -> usize {
        self.prepared_scalar_bytes()
            + self.rejected.capacity() * size_of::<(String, usize)>()
            + self
                .rejected
                .iter()
                .map(|(name, _)| name.capacity())
                .sum::<usize>()
            + self.exact.capacity() * size_of::<Option<Box<ExactRules>>>()
            + self
                .exact
                .iter()
                .flatten()
                .map(|rule| size_of::<ExactRules>() + rule.retained_bytes())
                .sum::<usize>()
    }

    pub fn max_pattern_states(&self) -> usize {
        self.scalar.max_pattern_states()
    }

    pub fn max_staging_bytes(&self) -> usize {
        self.scalar.max_staging_bytes()
    }

    pub fn arrow_storage(&self, index: usize) -> Storage {
        self.storage.get(index).copied().unwrap_or_default()
    }

    pub fn exact_rules(&self, index: usize) -> Option<&ExactRules> {
        self.exact.get(index).and_then(Option::as_deref)
    }

    pub fn has_exact_rules(&self) -> bool {
        !self.exact.is_empty()
    }

    pub fn predicates(&self) -> Option<&Plan> {
        self.predicates.as_ref()
    }

    pub fn nested(&self) -> Option<&LogicalSchema> {
        self.nested.as_ref()
    }

    pub fn take_nested(&mut self) -> Option<LogicalSchema> {
        self.nested.take()
    }

    pub fn arithmetic_bytes(&self) -> usize {
        if self.has_exact_rules() {
            ARITHMETIC_BYTES
        } else {
            0
        }
    }

    /// Build the logical tree needed for predicates on otherwise flat rows.
    pub fn flat_predicate_tree(
        &self,
    ) -> Result<Option<LogicalSchema>, licanius_engine::EngineError> {
        if self.nested.is_some() || self.predicates.is_none() {
            return Ok(None);
        }
        self.flat_tree().map(Some)
    }

    /// A logical root for flat fields that require nested reader semantics.
    pub fn flat_tree(&self) -> Result<LogicalSchema, licanius_engine::EngineError> {
        let names: Vec<_> = self
            .fields()
            .iter()
            .map(|field| field.name.clone())
            .collect();
        let lookup = names
            .iter()
            .cloned()
            .enumerate()
            .map(|(index, name)| (name, index))
            .collect();
        let fields = self
            .fields()
            .iter()
            .enumerate()
            .map(|(index, field)| Field {
                name_id: index as u32,
                node: Arc::new(Node::Nullable {
                    extension: None,
                    storage: Default::default(),
                    nullable: field.nullable,
                    inner: Arc::new(Node::Scalar { index }),
                }),
            })
            .collect();
        let root = Arc::new(Node::Struct {
            union: None,
            fields,
            lookup,
            max_key_chars: names.iter().map(String::len).max().unwrap_or(0),
        });
        LogicalSchema::new_flat_host(root, names)
    }
}

/// Visit each logical leaf once, returning the first blocker and its declaration path.
pub fn first_leaf_blocker(
    schema: &HostSchema,
    tree: Option<&LogicalSchema>,
    mut blocker: impl FnMut(usize) -> Option<&'static str>,
) -> Option<(&'static str, Vec<String>)> {
    fn visit<'a>(
        tree: &'a LogicalSchema,
        node: &Node,
        seen: &mut HashSet<*const Node>,
        path: &mut Vec<&'a str>,
        blocker: &mut impl FnMut(usize) -> Option<&'static str>,
    ) -> Option<&'static str> {
        if !seen.insert(std::ptr::from_ref(node)) {
            return None;
        }
        match node {
            Node::Scalar { index } => blocker(*index),
            Node::Nullable { inner, .. } => visit(tree, inner, seen, path, blocker),
            Node::List { item, .. } => visit(tree, item, seen, path, blocker),
            Node::Struct { fields, .. } => {
                for field in fields {
                    path.push(tree.name(field.name_id));
                    if let Some(feature) = visit(tree, &field.node, seen, path, blocker) {
                        return Some(feature);
                    }
                    path.pop();
                }
                None
            }
        }
    }

    use crate::diagnostic_path::capability_path;
    if let Some(tree) = tree {
        let mut path = Vec::new();
        let feature = visit(
            tree,
            tree.root(),
            &mut HashSet::new(),
            &mut path,
            &mut blocker,
        )?;
        Some((feature, capability_path(path.into_iter().take(16))))
    } else {
        schema
            .fields()
            .iter()
            .enumerate()
            .find_map(|(index, field)| {
                blocker(index).map(|feature| {
                    (
                        feature,
                        capability_path(std::iter::once(field.name.as_str())),
                    )
                })
            })
    }
}
