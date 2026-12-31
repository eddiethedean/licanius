//! Canonical extension matching and the bounded syntax-only Arrow JSON reader.
//! Dictionary values have no Field in arrow-schema. Preserve the marker's
//! physical level explicitly until matching against a transport descriptor.
use crate::CoreError;
use arrow_schema::{DataType, Field};
use licanius_engine::nested::Extension;
use serde_json::Value;
use std::{cell::Cell, collections::HashSet};

pub const NAME: &str = "ARROW:extension:name";
pub const PAYLOAD: &str = "ARROW:extension:metadata";
pub const LEVEL: &str = "licanius:dictionary_depth";
const BYTES: usize = 1 << 20;
const MEMBERS: usize = 4096;
const DEPTH: usize = 32;
const STRING: usize = 262144;
const NUMBER: usize = 1024;
pub const PARSER_BYTES: usize = 65536;
// Bounded decoded key storage, duplicate tables and transient string buffers.
pub const METADATA_BYTES: usize = 6 * BYTES + MEMBERS * 256 + PARSER_BYTES;

pub(crate) fn mark(field: &mut Field, ext: &Extension) {
    field.metadata_mut().insert(NAME, ext.name.clone());
    field.metadata_mut().insert(PAYLOAD, ext.parameters.clone());
}

pub fn level(field: &Field) -> usize {
    field
        .metadata()
        .get(LEVEL)
        .and_then(|s| s.parse().ok())
        .unwrap_or(0)
}

pub fn wrap_dictionary(field: &mut Field) {
    if field.metadata().contains_key(NAME) {
        let next = level(field) + 1;
        field.metadata_mut().insert(LEVEL, next.to_string());
    }
}

pub fn dictionary_value(field: &Field, value: &DataType) -> Field {
    let mut child = field.clone().with_data_type(value.clone());
    let depth = level(field);
    if depth == 0 {
        child.metadata_mut().remove(NAME);
        child.metadata_mut().remove(PAYLOAD);
    } else {
        child.metadata_mut().insert(LEVEL, (depth - 1).to_string());
    }
    child
}

pub fn timestamp(field: &Field) -> bool {
    level(field) == 0
        && field
            .metadata()
            .get(NAME)
            .is_some_and(|s| s == "arrow.timestamp_with_offset")
}

#[derive(Default)]
pub struct MetadataBudget {
    bytes: Cell<usize>,
    members: Cell<usize>,
}

impl MetadataBudget {
    pub fn matches(
        &self,
        expected: &Field,
        name: Option<&[u8]>,
        payload: Option<&[u8]>,
    ) -> Result<bool, CoreError> {
        let Some(wanted) = expected
            .metadata()
            .get(NAME)
            .filter(|_| level(expected) == 0)
        else {
            return Ok(name.is_none());
        };
        let Some(name) = name else { return Ok(false) };
        let name = std::str::from_utf8(name)
            .map_err(|_| CoreError::BatchSchema("invalid extension name"))?;
        if name != wanted {
            return Ok(false);
        }
        let raw = payload.unwrap_or_default();
        if matches!(
            name,
            "arrow.uuid" | "arrow.bool8" | "arrow.timestamp_with_offset"
        ) {
            return Ok(raw.is_empty());
        }
        let total = self
            .bytes
            .get()
            .checked_add(raw.len())
            .filter(|&n| n <= BYTES)
            .ok_or(CoreError::Limit("extension_metadata_bytes", BYTES))?;
        self.bytes.set(total);
        let mut params: Value = serde_json::from_str(&expected.metadata()[PAYLOAD])
            .map_err(|_| CoreError::InvalidOption("invalid extension parameters"))?;
        if raw.is_empty() {
            return Ok(params.as_object().is_some_and(|o| o.is_empty()));
        }
        std::str::from_utf8(raw)
            .map_err(|_| CoreError::BatchSchema("invalid extension metadata UTF-8"))?;
        let rank = match expected.data_type() {
            DataType::Struct(fields) if name == "arrow.variable_shape_tensor" => {
                fields.get(1).and_then(|shape| match shape.data_type() {
                    DataType::FixedSizeList(_, n) => Some(*n as usize),
                    _ => None,
                })
            }
            _ => params.get("shape").and_then(Value::as_array).map(Vec::len),
        };
        let mut reader = Reader {
            data: raw,
            pos: 0,
            metadata: true,
            members: self.members.get(),
        };
        let result = reader.object(name, &mut params, rank);
        self.members.set(reader.members);
        match result {
            Ok(equal) if reader.done() => Ok(equal),
            Err(ParseError::Limit(key, n)) => Err(CoreError::Limit(key, n)),
            _ => Err(CoreError::BatchSchema(
                "malformed or duplicate extension parameters",
            )),
        }
    }
}

enum ParseError {
    Syntax,
    Limit(&'static str, usize),
}
use ParseError::{Limit, Syntax};
type Parsed<T> = Result<T, ParseError>;
struct Reader<'a> {
    data: &'a [u8],
    pos: usize,
    metadata: bool,
    members: usize,
}

pub fn valid_json(data: &[u8]) -> Result<bool, CoreError> {
    if data.len() > BYTES {
        return Err(CoreError::Limit("json_bytes", BYTES));
    }
    let mut reader = Reader {
        data,
        pos: 0,
        metadata: false,
        members: 0,
    };
    match reader.value(0) {
        Ok(()) => Ok(reader.done()),
        Err(Syntax) => Ok(false),
        Err(Limit(key, n)) => Err(CoreError::Limit(key, n)),
    }
}

impl Reader<'_> {
    fn peek(&self) -> u8 {
        self.data.get(self.pos).copied().unwrap_or(0)
    }
    fn take(&mut self, ch: u8) -> bool {
        if self.peek() == ch {
            self.pos += 1;
            true
        } else {
            false
        }
    }
    fn ws(&mut self) {
        while matches!(self.peek(), b' ' | b'\t' | b'\r' | b'\n') {
            self.pos += 1;
        }
    }
    fn done(&mut self) -> bool {
        self.ws();
        self.pos == self.data.len()
    }
    fn string(&mut self) -> Parsed<()> {
        if !self.take(b'"') {
            return Err(Syntax);
        }
        let start = self.pos;
        loop {
            if self.take(b'"') {
                return Ok(());
            }
            match self.peek() {
                0..=31 => return Err(Syntax),
                b'\\' => {
                    self.pos += 1;
                    if self.take(b'u') {
                        for _ in 0..4 {
                            if !self.peek().is_ascii_hexdigit() {
                                return Err(Syntax);
                            }
                            self.pos += 1;
                        }
                    } else if matches!(
                        self.peek(),
                        b'"' | b'\\' | b'/' | b'b' | b'f' | b'n' | b'r' | b't'
                    ) {
                        self.pos += 1;
                    } else {
                        return Err(Syntax);
                    }
                }
                _ => self.pos += 1,
            }
            if !self.metadata && self.pos - start > STRING {
                return Err(Limit("json_string_bytes", STRING));
            }
        }
    }
    fn key(&mut self, keys: &mut HashSet<String>) -> Parsed<Option<String>> {
        if self.peek() != b'"' {
            return Err(Syntax);
        }
        self.members += 1;
        if self.members > MEMBERS {
            return Err(Limit("json_members", MEMBERS));
        }
        let start = self.pos;
        self.string()?;
        let key = if self.metadata {
            let s: String =
                serde_json::from_slice(&self.data[start..self.pos]).map_err(|_| Syntax)?;
            if !keys.insert(s.clone()) {
                return Err(Syntax);
            }
            Some(s)
        } else {
            None
        };
        self.ws();
        if !self.take(b':') {
            return Err(Syntax);
        }
        self.ws();
        Ok(key)
    }
    fn digits(&mut self, start: usize) -> Parsed<()> {
        if !self.peek().is_ascii_digit() {
            return Err(Syntax);
        }
        while self.peek().is_ascii_digit() {
            self.pos += 1;
            if !self.metadata && self.pos - start > NUMBER {
                return Err(Limit("json_number_bytes", NUMBER));
            }
        }
        Ok(())
    }
    fn value(&mut self, depth: usize) -> Parsed<()> {
        self.ws();
        match self.peek() {
            b'"' => self.string(),
            b'{' | b'[' => {
                if depth >= DEPTH {
                    return Err(Limit("json_depth", DEPTH));
                }
                let object = self.peek() == b'{';
                let close = if object { b'}' } else { b']' };
                self.pos += 1;
                self.ws();
                if self.take(close) {
                    return Ok(());
                }
                let mut keys = HashSet::new();
                loop {
                    if object {
                        self.key(&mut keys)?;
                    }
                    self.value(depth + 1)?;
                    self.ws();
                    if self.take(close) {
                        return Ok(());
                    }
                    if !self.take(b',') {
                        return Err(Syntax);
                    }
                    self.ws();
                }
            }
            b'-' | b'0'..=b'9' => {
                let start = self.pos;
                self.take(b'-');
                if !self.take(b'0') {
                    self.digits(start)?;
                }
                if self.take(b'.') {
                    self.digits(start)?;
                }
                if self.take(b'e') || self.take(b'E') {
                    if !self.take(b'+') {
                        self.take(b'-');
                    }
                    self.digits(start)?;
                }
                Ok(())
            }
            c => {
                let word: &[u8] = match c {
                    b'n' => b"null",
                    b'f' => b"false",
                    b't' => b"true",
                    _ => return Err(Syntax),
                };
                if !self.data[self.pos..].starts_with(word) {
                    return Err(Syntax);
                }
                self.pos += word.len();
                Ok(())
            }
        }
    }
    // Decode only the flat parameter vectors and strings used for matching.
    // Ignored metadata (including large nested arrays) is never materialized.
    fn object(&mut self, name: &str, params: &mut Value, rank: Option<usize>) -> Parsed<bool> {
        self.ws();
        if !self.take(b'{') {
            self.value(0)?;
            return Ok(false);
        }
        let expected = params.as_object_mut().ok_or(Syntax)?;
        self.ws();
        if self.take(b'}') {
            return Ok(expected.is_empty());
        }
        let mut keys = HashSet::new();
        let mut equal = true;
        loop {
            let key = self.key(&mut keys)?.ok_or(Syntax)?;
            let wanted = expected.remove(&key);
            if let Some(rank) = rank.filter(|_| {
                self.peek() == b'['
                    && (wanted.is_some()
                        || key == "permutation"
                        || (name == "arrow.variable_shape_tensor" && key == "uniform_shape"))
            }) {
                self.pos += 1;
                self.ws();
                let mut i = 0;
                if !self.take(b']') {
                    loop {
                        let start = self.pos;
                        self.value(2)?;
                        let fallback = if key == "permutation" {
                            Value::from(i)
                        } else {
                            Value::Null
                        };
                        let target = wanted.as_ref().and_then(|v| v.get(i)).unwrap_or(&fallback);
                        equal &= i < rank && self.scalar(start, target);
                        i += 1;
                        self.ws();
                        if self.take(b']') {
                            break;
                        }
                        if !self.take(b',') {
                            return Err(Syntax);
                        }
                        self.ws();
                    }
                }
                equal &= i == rank;
            } else {
                let start = self.pos;
                self.value(1)?;
                equal &= wanted.map_or(matches!(name, "arrow.json" | "arrow.opaque"), |v| {
                    self.scalar(start, &v)
                });
            }
            self.ws();
            if self.take(b'}') {
                return Ok(equal && expected.is_empty());
            }
            if !self.take(b',') {
                return Err(Syntax);
            }
            self.ws();
        }
    }
    fn scalar(&self, start: usize, wanted: &Value) -> bool {
        !matches!(self.data[start], b'[' | b'{')
            && serde_json::from_slice::<Value>(&self.data[start..self.pos])
                .is_ok_and(|v| &v == wanted)
    }
}

pub(crate) fn text<'a>(
    array: &'a dyn arrow_array::Array,
    index: usize,
    views: &'a crate::byte_views::ViewBuffers,
) -> Result<&'a [u8], CoreError> {
    use arrow_array::{
        BinaryArray, FixedSizeBinaryArray, LargeBinaryArray, LargeStringArray, StringArray,
        StringViewArray,
    };
    let a = array.as_any();
    let bytes = if let Some(s) = a.downcast_ref::<StringArray>() {
        return Ok(s.value(index).as_bytes());
    } else if let Some(s) = a.downcast_ref::<LargeStringArray>() {
        return Ok(s.value(index).as_bytes());
    } else if let Some(s) = a.downcast_ref::<StringViewArray>() {
        return Ok(s.value(index).as_bytes());
    } else if let Some(s) = a.downcast_ref::<BinaryArray>() {
        s.value(index)
    } else if let Some(s) = a.downcast_ref::<LargeBinaryArray>() {
        s.value(index)
    } else if let Some(s) = a.downcast_ref::<FixedSizeBinaryArray>() {
        crate::byte_views::value(s, index, views.get(array))?
    } else {
        return Err(CoreError::BatchSchema("invalid JSON storage"));
    };
    std::str::from_utf8(bytes).map_err(|_| CoreError::BatchSchema("invalid JSON UTF-8"))?;
    Ok(bytes)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn syntax_matches_independent_reader_on_mutations() {
        // The reference converts numbers and unicode escapes. Keep exponents
        // and lone surrogate escapes in separate syntax-only controls.
        let source = br#" {"a":[true,false,null,-12.25],"b":"x\nz"} "#;
        let mut seed = 200020u64;
        for _ in 0..10000 {
            let mut sample = *source;
            seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1);
            sample[seed as usize % source.len()] = ((seed >> 32) % 128) as u8;
            assert_eq!(
                valid_json(&sample),
                Ok(serde_json::from_slice::<Value>(&sample).is_ok()),
                "{sample:?}"
            );
        }
        assert_eq!(valid_json(br#"{"x":1e400,"x":"\uDEAD"}"#), Ok(true));
        assert_eq!(valid_json(b"[1,]"), Ok(false));
    }

    #[test]
    fn ignored_members_still_obey_schema_limits_and_unique_keys() {
        let mut field = Field::new("json", DataType::Utf8, false);
        field.metadata_mut().insert(NAME, "arrow.json");
        field.metadata_mut().insert(PAYLOAD, "{}");
        let check = |budget: &MetadataBudget, raw: &[u8]| {
            budget.matches(&field, Some(b"arrow.json"), Some(raw))
        };
        let budget = MetadataBudget::default();
        assert!(matches!(
            check(&budget, br#"{"a":[{"k":0,"\u006b":1}]}"#),
            Err(CoreError::BatchSchema(_))
        ));
        let mut padded = b"{}".to_vec();
        padded.resize(BYTES, b' ');
        let budget = MetadataBudget::default();
        assert_eq!(check(&budget, &padded), Ok(true));
        assert!(matches!(
            check(&budget, b" "),
            Err(CoreError::Limit(_, BYTES))
        ));
    }
}
