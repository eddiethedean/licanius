//! Strict JSON validation over the engine's bounded byte reader.
use licanius_core::{CoreError, ErrorCode, PrimitiveType, ScalarValue, nested::Node};
use licanius_engine::{
    json_reader::{JsonReader, ReadError, ReaderWorkspace, RecordKind},
    scalar_conversion::parse_json_number,
};

use crate::{
    contract::Contract,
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
    if parser.reader.begin_document()? {
        loop {
            let row = parser.scan.row;
            let kind = parser.reader.begin_record(
                &mut parser.workspace,
                row as usize,
                Some(options.max_rows),
            )?;
            let location = Location::default();
            if matches!(kind, RecordKind::Object) {
                parser.node(&contract.host.tree, location, 0)?;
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

struct Parser<'a, 'b> {
    reader: JsonReader<'a>,
    workspace: ReaderWorkspace,
    scan: &'b mut Scan<'a>,
}

impl Parser<'_, '_> {
    fn node(&mut self, node: &Node, location: Location, base: usize) -> Result<()> {
        let depth = location.depth + 1;
        if let Node::Nullable { nullable, inner } = node {
            if self.reader.peek() == Some(b'n') {
                self.reader.parse_literal(b"null")?;
                if !nullable {
                    self.scan.record(location, ErrorCode::NullNotAllowed)?;
                }
                return Ok(());
            }
            return self.node(inner, location, base);
        }
        match node {
            Node::Struct { fields, .. } if self.reader.peek() == Some(b'{') => {
                let bindings = self.scan.bindings(node, location.depth == 0);
                self.scan.begin(base, fields.len());
                let (keys, mut closed) = self.reader.begin_object(&mut self.workspace, depth)?;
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
            } if self.reader.peek() == Some(b'[') => {
                let mut closed = self.reader.begin_array(&mut self.workspace, depth)?;
                let mut len = 0;
                while !closed {
                    self.node(item, location.item(len), base)?;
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
            return Ok(field.check_scalar(ScalarValue::Boolean(value)));
        }
        if primitive.is_text() && token == Some(b'"') {
            if let Some(value) = self.reader.try_borrow_string() {
                return self.scan.text(index, value);
            }
            let result = self.reader.parse_string(&mut self.workspace, false)?;
            if result.invalid_unicode.is_some() {
                return Ok(Some(ErrorCode::InvalidUnicode));
            }
            let value = std::str::from_utf8(&self.workspace.string_scratch)
                .map_err(|_| fail("invalid_json", "invalid UTF-8 in string"))?;
            return self.scan.text(index, value);
        }
        if !primitive.is_variable()
            && primitive != PrimitiveType::Bool
            && matches!(token, Some(b'-' | b'0'..=b'9'))
        {
            let (text, kind) = self.reader.read_number()?;
            return Ok(
                match parse_json_number(text, kind, primitive.into(), false) {
                    Ok(value) => field.check_scalar(value),
                    Err(code) => Some(code),
                },
            );
        }
        self.reader.skip_value(&mut self.workspace, depth)?;
        Ok(Some(ErrorCode::TypeMismatch))
    }
}
