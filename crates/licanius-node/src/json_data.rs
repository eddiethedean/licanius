//! Strict JSON validation over the engine's bounded byte reader.
use licanius_core::{
    CoreError, ErrorCode, PrimitiveType, ScalarValue,
    nested::{Field, Node},
};
use licanius_engine::{
    json_number,
    json_reader::{JsonReader, ReadError, ReaderWorkspace, RecordKind},
};

use crate::{
    contract::{Bindings, Contract},
    error::{Result, fail, limit},
    report::Report,
    row::{Location, RowOptions, Scan},
};

impl From<ReadError> for crate::error::Failure {
    fn from(error: ReadError) -> Self {
        match error {
            ReadError::Document { code, offset } => {
                fail("invalid_json", format!("{code} at byte {offset}"))
            }
            ReadError::Limit { name, value } => {
                limit(if name == "max_rows" { "maxRows" } else { name }, value)
            }
            ReadError::CountOverflow => fail("count_overflow", "JSON row count overflow"),
            ReadError::Interrupted => fail("execution", "JSON validation interrupted"),
        }
    }
}

pub fn validate(contract: &Contract, options: &RowOptions, bytes: &[u8]) -> Result<Report> {
    let (strings, keys, frames) =
        ReaderWorkspace::planned_bytes().ok_or(CoreError::WorkspaceOverflow)?;
    let mut scan = Scan::new(contract, options, strings + keys + frames)?;
    let mut parser = Parser {
        reader: JsonReader::new(bytes),
        workspace: ReaderWorkspace::try_new()
            .map_err(|_| fail("memory_budget", "could not allocate JSON workspace"))?,
        scan: &mut scan,
    };
    // Flat numeric declarations need neither path construction nor operand
    // capture when the producer emits every primary spelling in order.
    let mut flat = !options.coerce
        && contract.nested.is_none()
        && contract.schema.predicates().is_none()
        && !contract.schema.has_exact_rules()
        && contract
            .schema
            .fields()
            .iter()
            .all(|f| !f.primitive.is_variable() && f.primitive != PrimitiveType::Bool)
        && contract.bindings.fields.iter().all(|f| f.plain_json_key);
    if parser.reader.begin_document()? {
        loop {
            let row = parser.scan.row;
            let kind = parser.reader.begin_record(
                &mut parser.workspace,
                row as usize,
                Some(options.max_rows),
            )?;
            parser.scan.begin_row();
            if flat && matches!(kind, RecordKind::Object) {
                if parser.ordered_numbers(contract)? {
                    parser.scan.row += 1;
                    if !parser.reader.finish_record()? {
                        break;
                    }
                    continue;
                }
                // Avoid repeated speculation on unordered or mixed-shape documents.
                flat = false;
                parser.workspace.begin_row();
                parser.scan.rollback_row();
            }
            let location = Location::default();
            if matches!(kind, RecordKind::Object) {
                let start = parser.reader.clone();
                let mut result = parser.node(&contract.host.tree, location, 0);
                if parser.scan.restart_row() {
                    parser.reader = start;
                    parser.workspace.begin_row();
                    result = parser.node(&contract.host.tree, location, 0);
                }
                result?;
                if contract.schema.predicates().is_some() {
                    parser.scan.evaluate(location)?;
                }
            } else {
                parser.reader.skip_value(&mut parser.workspace, 1)?;
                parser.scan.record(location, ErrorCode::InvalidRow)?;
            }
            parser.scan.row += 1;
            if !parser.reader.finish_record()? {
                break;
            }
        }
    }
    scan.finish()
}

pub fn embedded(
    scan: &mut Scan<'_>,
    node: &Node,
    bytes: &[u8],
    loc: Location,
    base: usize,
) -> Result<()> {
    // Fixed parser storage was reserved before acquisition.
    scan.embedded_workspace(bytes.len())?;
    let mut workspace = scan.embedded_parser.take().expect("embedded plan");
    // Do not emit inner findings until the entire payload is well formed.
    let mut reader = JsonReader::new(bytes);
    let checked = (|| {
        reader.begin_embedded(&mut workspace)?;
        reader.skip_value(&mut workspace, 1)?;
        reader.finish_embedded()
    })();
    match checked {
        Err(ReadError::Document { .. }) => {
            scan.embedded_parser = Some(workspace);
            return scan.malformed(loc);
        }
        Err(error) => return Err(error.into()),
        Ok(()) => {}
    }
    let mut reader = JsonReader::new(bytes);
    reader.begin_embedded(&mut workspace)?;
    let mut parser = Parser {
        reader,
        workspace,
        scan,
    };
    parser.node(node, loc, base)?;
    parser.reader.finish_embedded()?;
    parser.scan.embedded_parser = Some(parser.workspace);
    Ok(())
}

struct Parser<'a, 'b, 'c> {
    reader: JsonReader<'a>,
    workspace: ReaderWorkspace,
    scan: &'b mut Scan<'c>,
}

impl Parser<'_, '_, '_> {
    // Only commit a full ordered object. The caller rolls back provisional
    // findings if a later spelling, extra key or null needs general binding.
    fn ordered_numbers(&mut self, contract: &Contract) -> Result<bool> {
        let mut reader = self.reader.clone();
        let (keys, mut closed) = reader.begin_object(&mut self.workspace, 1)?;
        for (index, (binding, field)) in contract
            .bindings
            .fields
            .iter()
            .zip(contract.schema.compiled_fields())
            .enumerate()
        {
            if closed || reader.match_key(&binding.primary)?.is_none() {
                return Ok(false);
            }
            reader.require_colon()?;
            if !matches!(reader.peek(), Some(b'-' | b'0'..=b'9')) {
                return Ok(false);
            }
            let code = match json_number::read(&mut reader, field.spec().primitive.into(), false)? {
                Ok(value) => field.check_scalar(value),
                Err(code) => Some(code),
            };
            if let Some(code) = code {
                let Node::Struct { fields, .. } = contract.host.tree.as_ref() else {
                    unreachable!("validated root")
                };
                self.scan.record(
                    Location::default().field(fields[index].name_id, index),
                    code,
                )?;
            }
            closed = reader.finish_object_member(&mut self.workspace)?;
        }
        if closed {
            self.workspace.close_object_keys(keys);
            self.reader = reader;
        }
        Ok(closed)
    }

    // Resolve every key of an object, then return to its opening brace.
    fn names(
        &mut self,
        fields: &[Field],
        bindings: &Bindings,
        location: Location,
        base: usize,
    ) -> Result<()> {
        let start = self.reader.clone();
        let depth = location.depth + 1;
        self.scan.begin(base, fields.len());
        let (keys, mut closed) = self.reader.begin_object(&mut self.workspace, depth)?;
        while !closed {
            let offset = self.reader.decode_object_key(&mut self.workspace)?;
            self.reader
                .track_decoded_key(&mut self.workspace, keys, offset)?;
            let key = std::str::from_utf8(&self.workspace.string_scratch)
                .map_err(|_| fail("invalid_json", "invalid UTF-8 in object key"))?;
            self.scan.resolve_name(bindings, base, key);
            self.reader.require_colon()?;
            self.reader.skip_value(&mut self.workspace, depth + 1)?;
            closed = self.reader.finish_object_member(&mut self.workspace)?;
        }
        self.workspace.close_object_keys(keys);
        self.reader = start;
        self.scan.finish_names(base, fields.len());
        Ok(())
    }

    fn node(&mut self, node: &Node, location: Location, base: usize) -> Result<()> {
        let depth = location.depth + 1;
        if let Node::Nullable {
            nullable, inner, ..
        } = node
        {
            if self.reader.peek() == Some(b'n') {
                self.reader.parse_literal(b"null")?;
                if *nullable {
                    self.scan.null(location);
                } else {
                    self.scan.record(location, ErrorCode::NullNotAllowed)?;
                }
                return Ok(());
            }
            return self.node(inner, location, base);
        }
        match node {
            Node::Struct { fields, .. } if self.reader.peek() == Some(b'{') => {
                let bindings = self.scan.bindings(node, location.depth == 0);
                let names_first = self.scan.names_first(bindings);
                if names_first {
                    self.names(fields, bindings, location, base)?;
                }
                let (keys, mut closed) = self.reader.begin_object(&mut self.workspace, depth)?;
                // Primary spellings are distinct by construction. As long as
                // they arrive in order, we need neither hashing nor a seen map.
                let mut matched = 0;
                while !names_first && !closed && matched < fields.len() {
                    let binding = &bindings.fields[matched];
                    if !binding.plain_json_key || self.reader.match_key(&binding.primary)?.is_none()
                    {
                        break;
                    }
                    self.reader.require_colon()?;
                    let field = &fields[matched];
                    let child = || location.field(field.name_id, matched);
                    // Construct a full diagnostic path only on a finding or
                    // when descending into another container.
                    if let Node::Nullable { inner, .. } = field.node.as_ref()
                        && let Node::Scalar { index } = inner.as_ref()
                        && self.reader.peek() != Some(b'n')
                    {
                        if let Some(code) = self.scalar(*index, depth + 1)? {
                            self.scan.record(child(), code)?;
                        }
                    } else {
                        self.node(&field.node, child(), base + fields.len())?;
                    }
                    matched += 1;
                    closed = self.reader.finish_object_member(&mut self.workspace)?;
                }
                if closed && matched == fields.len() {
                    self.workspace.close_object_keys(keys);
                    return Ok(());
                }

                // A later escaped spelling can duplicate any prior key.
                // Seed the general reader before decoding the first miss.
                if !names_first {
                    self.scan.begin(base, fields.len());
                    self.scan.mark_read(base, matched);
                }
                if !closed {
                    for binding in &bindings.fields[..matched] {
                        self.workspace.string_scratch.clear();
                        self.workspace
                            .string_scratch
                            .extend_from_slice(binding.primary.as_bytes());
                        self.reader.track_decoded_key(
                            &mut self.workspace,
                            keys,
                            self.reader.cursor(),
                        )?;
                    }
                }
                while !closed {
                    let offset = self.reader.decode_object_key(&mut self.workspace)?;
                    self.reader
                        .track_decoded_key(&mut self.workspace, keys, offset)?;
                    let key = std::str::from_utf8(&self.workspace.string_scratch)
                        .map_err(|_| fail("invalid_json", "invalid UTF-8 in object key"))?;
                    let select = self.scan.member(fields, bindings, base, location, key)?;
                    self.reader.require_colon()?;
                    if let Some((index, child)) = select {
                        self.node(&fields[index].node, child, base + fields.len())?;
                    } else {
                        self.reader.skip_value(&mut self.workspace, depth + 1)?;
                    }
                    closed = self.reader.finish_object_member(&mut self.workspace)?;
                }
                self.workspace.close_object_keys(keys);
                self.scan.missing(fields, base, location)?;
            }
            Node::List {
                minimum,
                maximum,
                item,
                ..
            } if self.reader.peek() == Some(b'[') => {
                let mut closed = self.reader.begin_array(&mut self.workspace, depth)?;
                let mut len = 0;
                while !closed {
                    self.node(item, location.item(len), base)?;
                    if self.scan.contract.schema.predicates().is_some() {
                        self.scan.evaluate(location.item(len))?;
                    }
                    len += 1;
                    closed = self.reader.finish_array_item(&mut self.workspace)?;
                }
                self.scan.list_length(location, len, *minimum, *maximum)?;
            }
            Node::Scalar { index } => {
                if let Some(code) = self.scalar(*index, depth)? {
                    self.scan.record(location, code)?;
                }
            }
            _ => {
                self.reader.skip_value(&mut self.workspace, depth)?;
                self.scan.record(location, ErrorCode::TypeMismatch)?;
            }
        }
        Ok(())
    }

    fn scalar(&mut self, index: usize, depth: usize) -> Result<Option<ErrorCode>> {
        let field = self
            .scan
            .contract
            .schema
            .field(index)
            .expect("compiled field");
        let primitive = field.spec().primitive;
        let token = self.reader.peek();
        if primitive == PrimitiveType::Bool && matches!(token, Some(b't' | b'f')) {
            let value = token == Some(b't');
            self.reader
                .parse_literal(if value { b"true" } else { b"false" })?;
            return Ok(self.scan.scalar(index, ScalarValue::Boolean(value)));
        }
        if (primitive.is_text() || (self.scan.coerce && !primitive.is_variable()))
            && token == Some(b'"')
        {
            if let Some(value) = self.reader.try_borrow_string() {
                if !primitive.is_text() {
                    return Ok(self.scan.converted_text(index, value));
                }
                return self.scan.text(index, value);
            }
            let result = self.reader.parse_string(&mut self.workspace, false)?;
            if result.invalid_unicode.is_some() {
                return Ok(Some(if primitive.is_text() {
                    ErrorCode::InvalidUnicode
                } else {
                    self.scan.invalid_conversion_text(index)
                }));
            }
            let value = std::str::from_utf8(&self.workspace.string_scratch)
                .map_err(|_| fail("invalid_json", "invalid UTF-8 in string"))?;
            if !primitive.is_text() {
                return Ok(self.scan.converted_text(index, value));
            }
            return self.scan.text(index, value);
        }
        if self.scan.contract.schema.exact_rules(index).is_none()
            && !primitive.is_variable()
            && (self.scan.coerce || primitive != PrimitiveType::Bool)
            && matches!(token, Some(b'-' | b'0'..=b'9'))
        {
            return Ok(
                match json_number::read(&mut self.reader, primitive.into(), self.scan.coerce)? {
                    Ok(value) if self.scan.contract.schema.predicates().is_none() => {
                        field.check_scalar(value)
                    }
                    Ok(value) => self.scan.scalar(index, value),
                    Err(code) => Some(code),
                },
            );
        }
        self.reader.skip_value(&mut self.workspace, depth)?;
        Ok(Some(ErrorCode::TypeMismatch))
    }
}
