//! Version 1 JSON admission. Charge decoded tokens before storing them and
//! reject duplicate decoded keys, including those in unsupported declarations.
use serde::de::{DeserializeSeed, Error, MapAccess, SeqAccess, Visitor};
use serde_json::{Map, Value};

use crate::ContractLimits;
use crate::error::{Failure, Result, limit, reserve, schema};

pub struct Budget<'a> {
    pub limits: &'a ContractLimits,
    pub workspace: usize,
    fields: usize,
    metadata: usize,
    nodes: usize,
    pattern: bool,
    failure: Option<Failure>,
}

impl<'a> Budget<'a> {
    pub fn new(limits: &'a ContractLimits) -> Self {
        Self {
            limits,
            workspace: 0,
            fields: 0,
            metadata: 0,
            nodes: 0,
            pattern: false,
            failure: None,
        }
    }

    pub fn charge(&mut self, bytes: usize) -> Result<()> {
        self.workspace = self
            .workspace
            .checked_add(bytes)
            .ok_or_else(|| schema("contract reservation overflow"))?;
        reserve(self.workspace, self.limits.workspace)
    }

    pub fn pattern(&mut self) -> Result<()> {
        if !self.pattern {
            // Patterns compile serially. Reserve one compiler's temporary
            // state and the shared limit for retained scalar rule state.
            self.charge(12 * 1024 * 1024)?;
            self.pattern = true;
        }
        Ok(())
    }

    pub fn node(&mut self, depth: usize, count: usize) -> Result<()> {
        self.nodes += count;
        if depth > 16 || self.nodes > 4096 {
            return Err(schema("contract exceeds the expanded schema limit"));
        }
        self.charge(count * 512)
    }

    fn field(&mut self) -> Result<()> {
        self.fields += 1;
        if self.fields > self.limits.fields {
            return Err(limit("maxFields", self.limits.fields));
        }
        self.charge(512)
    }

    pub fn check_metadata(&mut self, value: &Value) -> Result<()> {
        match value {
            Value::String(text) => self.metadata += text.len(),
            Value::Object(entries)
                if entries.get("kind").and_then(Value::as_str) == Some("binary")
                    && entries.get("value").and_then(Value::as_str).is_some() =>
            {
                self.metadata += "binary".len() + entries["value"].as_str().unwrap().len() / 2;
            }
            Value::Object(entries) => {
                for value in entries.values() {
                    self.check_metadata(value)?;
                }
            }
            Value::Array(entries) => {
                for value in entries {
                    self.check_metadata(value)?;
                }
            }
            _ => {}
        }
        if self.metadata > self.limits.metadata {
            return Err(limit("maxMetadataBytes", self.limits.metadata));
        }
        Ok(())
    }

    fn checked<E: Error>(&mut self, result: Result<()>) -> std::result::Result<(), E> {
        result.map_err(|failure| {
            self.failure = Some(failure);
            E::custom("contract limit")
        })
    }

    pub fn parse(&mut self, input: &[u8]) -> Result<Value> {
        if input.len() > self.limits.artifact {
            return Err(limit("maxArtifactBytes", self.limits.artifact));
        }
        // serde_json can allocate token scratch before delivering a borrowed
        // or decoded string. Reserve it from the bounded original byte view.
        self.charge(128 + 4 * input.len())?;
        let mut decoder = serde_json::Deserializer::from_slice(input);
        let result = Seed {
            budget: self,
            depth: 1,
            declarations: false,
            field: false,
        }
        .deserialize(&mut decoder)
        .and_then(|value| decoder.end().map(|()| value));
        result.map_err(|_| {
            self.failure
                .take()
                .unwrap_or_else(|| schema("malformed contract JSON"))
        })
    }
}

struct Seed<'a, 'b> {
    budget: &'a mut Budget<'b>,
    depth: usize,
    declarations: bool,
    field: bool,
}

impl<'de> DeserializeSeed<'de> for Seed<'_, '_> {
    type Value = Value;

    fn deserialize<D: serde::Deserializer<'de>>(
        self,
        decoder: D,
    ) -> std::result::Result<Value, D::Error> {
        if self.field {
            let result = self.budget.field();
            self.budget.checked(result)?;
        }
        let result = self.budget.charge(96);
        self.budget.checked(result)?;
        decoder.deserialize_any(self)
    }
}

impl Seed<'_, '_> {
    fn container<E: Error>(&mut self) -> std::result::Result<(), E> {
        if self.depth > self.budget.limits.depth {
            return self
                .budget
                .checked(Err(limit("maxDepth", self.budget.limits.depth)));
        }
        Ok(())
    }
}

impl<'de> Visitor<'de> for Seed<'_, '_> {
    type Value = Value;

    fn expecting(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        out.write_str("a version 1 JSON value")
    }

    fn visit_bool<E: Error>(self, value: bool) -> std::result::Result<Value, E> {
        Ok(value.into())
    }

    fn visit_unit<E: Error>(self) -> std::result::Result<Value, E> {
        Ok(Value::Null)
    }

    fn visit_u64<E: Error>(self, value: u64) -> std::result::Result<Value, E> {
        Ok(value.into())
    }

    fn visit_i64<E: Error>(self, value: i64) -> std::result::Result<Value, E> {
        Ok(value.into())
    }

    fn visit_str<E: Error>(self, value: &str) -> std::result::Result<Value, E> {
        let result = self.budget.charge(4 * value.len());
        self.budget.checked(result)?;
        Ok(Value::String(value.to_owned()))
    }

    fn visit_seq<A: SeqAccess<'de>>(
        mut self,
        mut input: A,
    ) -> std::result::Result<Value, A::Error> {
        self.container()?;
        let mut items = Vec::new();
        while let Some(value) = input.next_element_seed(Seed {
            budget: self.budget,
            depth: self.depth + 1,
            declarations: false,
            field: self.declarations,
        })? {
            items.push(value);
        }
        Ok(Value::Array(items))
    }

    fn visit_map<A: MapAccess<'de>>(
        mut self,
        mut input: A,
    ) -> std::result::Result<Value, A::Error> {
        self.container()?;
        let mut items = Map::new();
        while let Some(name) = input.next_key::<String>()? {
            if items.contains_key(&name) {
                self.budget
                    .checked(Err(schema("duplicate contract JSON member")))?;
            }
            let result = self.budget.charge(96 + name.len() * 2);
            self.budget.checked(result)?;
            let value = input.next_value_seed(Seed {
                budget: self.budget,
                depth: self.depth + 1,
                declarations: name == "fields" || name == "excluded",
                field: false,
            })?;
            items.insert(name, value);
        }
        Ok(Value::Object(items))
    }
}
