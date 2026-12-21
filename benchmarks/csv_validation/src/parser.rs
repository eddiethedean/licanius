use memchr::{memchr, memchr3};
use std::{ops::Range, str};

use crate::{CsvDocumentError, RecordLimit, reserve};
use pyo3::prelude::*;

pub enum Cell {
    Input(Range<usize>),
    Unescaped(Range<usize>),
}

pub struct Records {
    max_record_bytes: usize,
    field_limit: usize,
    width: usize,
    pub cells: Vec<Cell>,
    pub extra: bool,
    unescaped: Vec<u8>,
}

impl Records {
    pub fn new(width: usize, max_record_bytes: usize, field_limit: isize) -> PyResult<Self> {
        Ok(Self {
            max_record_bytes,
            field_limit: field_limit.max(0) as usize,
            width,
            cells: reserve(width)?,
            extra: false,
            unescaped: reserve(max_record_bytes)?,
        })
    }

    pub fn capacity_bytes(&self) -> usize {
        self.cells.capacity() * size_of::<Cell>() + self.unescaped.capacity()
    }

    fn bytes<'a>(&'a self, window: &'a [u8], cell: &Cell) -> &'a [u8] {
        match cell {
            Cell::Input(span) => &window[span.clone()],
            Cell::Unescaped(span) => &self.unescaped[span.clone()],
        }
    }

    pub fn text<'a>(&'a self, window: &'a [u8], cell: &Cell) -> &'a str {
        str::from_utf8(self.bytes(window, cell)).expect("validated UTF-8 cell")
    }

    pub fn next(&mut self, remaining: &[u8], offset: u64) -> PyResult<Option<usize>> {
        self.cells.clear();
        self.unescaped.clear();
        self.extra = false;
        if remaining.is_empty() {
            return Ok(None);
        }
        let window = &remaining[..remaining.len().min(self.max_record_bytes)];
        let clipped = window.len() != remaining.len();
        let mut cursor = 0;
        // An empty physical line represents zero fields. DictReader skips it in data.
        if !matches!(window[0], b'\r' | b'\n') {
            loop {
                let start = cursor;
                let cell = if window.get(cursor) == Some(&b'"') {
                    quoted(window, &mut cursor, &mut self.unescaped, offset, clipped)?
                } else {
                    let tail = &window[cursor..];
                    let width = match memchr3(b',', b'\r', b'\n', tail) {
                        Some(width) => width,
                        None if clipped => return Err(limit()),
                        None => tail.len(),
                    };
                    cursor += width;
                    Cell::Input(start..cursor)
                };
                let text = str::from_utf8(self.bytes(window, &cell)).map_err(|_| {
                    let cell_start = match &cell {
                        Cell::Input(span) => span.start,
                        Cell::Unescaped(_) => start,
                    };
                    document("invalid_utf8", offset + cell_start as u64)
                })?;
                if text.len() > self.field_limit && text.chars().count() > self.field_limit {
                    return Err(document("field_size_limit", offset + start as u64));
                }
                if self.cells.len() < self.width {
                    self.cells.push(cell);
                } else {
                    self.extra = true;
                }
                if window.get(cursor) != Some(&b',') {
                    break;
                }
                cursor += 1;
            }
        }
        let consumed = match window.get(cursor) {
            Some(b'\r') if remaining.get(cursor + 1) == Some(&b'\n') => cursor + 2,
            Some(b'\n' | b'\r') => cursor + 1,
            None if !clipped => cursor,
            None => return Err(limit()),
            _ => {
                return Err(document(
                    "invalid_record_terminator",
                    offset + cursor as u64,
                ));
            }
        };
        if consumed > self.max_record_bytes {
            return Err(limit());
        }
        Ok(Some(consumed))
    }
}

fn quoted(
    window: &[u8],
    cursor: &mut usize,
    scratch: &mut Vec<u8>,
    offset: u64,
    clipped: bool,
) -> PyResult<Cell> {
    let start = *cursor;
    let mut segment = start + 1;
    let decoded_start = scratch.len();
    loop {
        let Some(width) = memchr(b'"', &window[segment..]) else {
            return Err(if clipped {
                limit()
            } else {
                document("unclosed_quote", offset + start as u64)
            });
        };
        let end = segment + width;
        if window.get(end + 1) == Some(&b'"') {
            scratch.extend_from_slice(&window[segment..end]);
            scratch.push(b'"');
            segment = end + 2;
            continue;
        }
        *cursor = end + 1;
        if scratch.len() == decoded_start {
            return Ok(Cell::Input(segment..end));
        }
        scratch.extend_from_slice(&window[segment..end]);
        return Ok(Cell::Unescaped(decoded_start..scratch.len()));
    }
}

fn document(code: &'static str, offset: u64) -> PyErr {
    CsvDocumentError::new_err((code, offset))
}

fn limit() -> PyErr {
    RecordLimit::new_err("CSV logical record exceeded its byte limit")
}
