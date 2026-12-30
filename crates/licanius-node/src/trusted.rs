//! Bounded projection of resolved declarations for the optional JS scanner.
//! Emit data only. The native compiler still validates the entire contract.
use std::collections::HashMap;

use licanius_core::{
    BoundValue, FieldSpec, Member, PrimitiveType, ScalarRuleDeclaration, ScalarValue, nested::Node,
};
use serde_json::{Value, json};

use crate::{contract::Bindings, json::Budget};

const PLAN_BYTES: usize = 32 * 1024;
const MAX_NODES: usize = 32;
const PROJECTION_WORKSPACE: usize = 512 * 1024;

pub fn project(
    budget: &mut Budget<'_>,
    tree: &Node,
    root: &Bindings,
    nested: &HashMap<usize, Bindings>,
    specs: &[FieldSpec],
    rules: &[Option<ScalarRuleDeclaration>],
) -> Option<String> {
    // The optional projection must never make an otherwise valid contract
    // fail admission. Cover the temporary JSON tree, escaped literals and
    // output buffer before allocating any of them.
    if specs.len() > MAX_NODES
        || budget.limits.workspace.saturating_sub(budget.workspace) < PROJECTION_WORKSPACE
    {
        return None;
    }
    budget.charge(PROJECTION_WORKSPACE).ok()?;
    let mut plan = Projection {
        nested,
        specs,
        rules,
        nodes: MAX_NODES,
        strings: 16 * 1024,
        members: 64,
    };
    let data = plan.node(tree, Some(root))?;
    let mut output = vec![0; PLAN_BYTES];
    let mut writer = std::io::Cursor::new(output.as_mut_slice());
    serde_json::to_writer(&mut writer, &data).ok()?;
    let size = writer.position() as usize;
    output.truncate(size);
    output.shrink_to_fit();
    String::from_utf8(output).ok()
}

struct Projection<'a> {
    nested: &'a HashMap<usize, Bindings>,
    specs: &'a [FieldSpec],
    rules: &'a [Option<ScalarRuleDeclaration>],
    nodes: usize,
    strings: usize,
    members: usize,
}

impl Projection<'_> {
    fn text(&mut self, text: &str) -> Option<Value> {
        self.strings = self.strings.checked_sub(text.len())?;
        Some(Value::String(text.to_owned()))
    }

    fn node(&mut self, node: &Node, root: Option<&Bindings>) -> Option<Value> {
        if let Node::Nullable {
            nullable, inner, ..
        } = node
        {
            let mut data = self.node(inner, None)?;
            data["nullable"] = json!(nullable);
            return Some(data);
        }
        self.nodes = self.nodes.checked_sub(1)?;
        match node {
            Node::Struct { fields, .. } => {
                if fields.len() > self.nodes {
                    return None;
                }
                let bindings =
                    root.or_else(|| self.nested.get(&(std::ptr::from_ref(node) as usize)))?;
                let mut children = Vec::with_capacity(fields.len());
                for (field, binding) in fields.iter().zip(&bindings.fields) {
                    let mut child = self.node(&field.node, None)?;
                    child["key"] = self.text(&binding.primary)?;
                    children.push(child);
                }
                let mut data = json!({ "kind": "object" });
                data["fields"] = Value::Array(children);
                Some(data)
            }
            Node::List {
                minimum,
                maximum,
                item,
                ..
            } => {
                let mut data = json!({ "kind": "array", "min": minimum, "max": maximum });
                data["item"] = self.node(item, None)?;
                Some(data)
            }
            Node::Scalar { index } => self.scalar(*index),
            Node::Nullable { .. } => unreachable!(),
        }
    }

    fn scalar(&mut self, index: usize) -> Option<Value> {
        use PrimitiveType::*;
        let spec = &self.specs[index];
        let kind = match spec.primitive {
            Int8 => "i8",
            Int16 => "i16",
            Int32 => "i32",
            Int64 => "i64",
            UInt8 => "u8",
            UInt16 => "u16",
            UInt32 => "u32",
            UInt64 => "u64",
            Float32 => "f32",
            Float64 => "f64",
            Bool => "bool",
            Utf8 => "text",
            _ => return None,
        };
        if spec.rules.multiple_of.is_some() && matches!(spec.primitive, Float32 | Float64) {
            return None; // exact dyadic divisibility stays native
        }
        let mut data = json!({
            "kind": kind,
            "lower": spec.lower.map(|b| literal(b.value)),
            "upper": spec.upper.map(|b| literal(b.value)),
            "openLower": spec.lower.is_some_and(|b| !b.inclusive),
            "openUpper": spec.upper.is_some_and(|b| !b.inclusive),
            "eq": spec.rules.equal.map(literal),
            "ne": spec.rules.not_equal.map(literal),
            "multiple": spec.rules.multiple_of.map(literal),
        });
        if let Some(rules) = &self.rules[index] {
            if rules.format.is_some() || rules.pattern.is_some() {
                return None;
            }
            if spec.primitive == Utf8 {
                data["min"] = json!(rules.length.min);
                data["max"] = json!(rules.length.max);
                data["minBytes"] = json!(rules.byte_length.min);
                data["maxBytes"] = json!(rules.byte_length.max);
                data["notBlank"] = json!(rules.not_blank);
                for (key, value) in [
                    ("prefix", &rules.prefix),
                    ("suffix", &rules.suffix),
                    ("contains", &rules.substring),
                ] {
                    if let Some(value) = value {
                        data[key] = self.text(value)?;
                    }
                }
            }
            if let Some(members) = &rules.membership {
                self.members = self.members.checked_sub(members.len())?;
                let mut values = Vec::with_capacity(members.len());
                for m in members {
                    values.push(match m {
                        Member::Text(s) => self.text(s)?,
                        Member::Scalar(ScalarValue::Unsigned(n)) => json!(n.to_string()),
                        Member::Scalar(ScalarValue::Signed(n)) => json!(n.to_string()),
                        Member::Scalar(ScalarValue::Float(n)) => json!(n),
                        Member::Scalar(ScalarValue::Boolean(b)) => json!(b),
                        Member::Binary(_) => return None,
                    });
                }
                data["members"] = Value::Array(values);
            }
        }
        Some(data)
    }
}

// Decimal strings preserve full-width integers until JS constructs BigInts.
fn literal(value: BoundValue) -> Value {
    match value {
        BoundValue::Integer(n) => json!(n.to_string()),
        BoundValue::Signed(n) => json!(n.to_string()),
        BoundValue::Float(n) => json!(n),
        BoundValue::Boolean(b) => json!(b),
    }
}
