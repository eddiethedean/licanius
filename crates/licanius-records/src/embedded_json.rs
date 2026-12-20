//! Materialize one embedded JSON value within the records operation's workspace.
use licanius_engine::{
    json_reader::{JsonReader, MAX_RECORD_BYTES, ReadError, ReaderWorkspace},
    scalar_conversion::JsonNumberKind,
};
use pyo3::{
    prelude::*,
    types::{PyBytes, PyDict, PyFloat, PyInt, PyList, PyString},
};

use crate::errors::{NativeLimitExceededError, memory_budget_error};

#[pyfunction]
pub fn embedded_json_workspace() -> (usize, usize) {
    let (strings, keys, frames) = ReaderWorkspace::planned_bytes().expect("fixed JSON capacities");
    (strings + keys + frames, MAX_RECORD_BYTES)
}

#[derive(Debug)]
enum DecodeError {
    Reader(ReadError),
    Python(PyErr),
}

impl From<ReadError> for DecodeError {
    fn from(error: ReadError) -> Self {
        Self::Reader(error)
    }
}

impl From<PyErr> for DecodeError {
    fn from(error: PyErr) -> Self {
        Self::Python(error)
    }
}

struct Decoder<'py, 'source, 'workspace, F> {
    py: Python<'py>,
    reader: JsonReader<'source, F>,
    workspace: &'workspace mut ReaderWorkspace,
    remaining: usize,
    budget: usize,
}

impl<'py, F: FnMut() -> bool> Decoder<'py, '_, '_, F> {
    // Account separately from normalized output. This includes headroom for
    // Python container growth and the canonicalized copy of decoded containers.
    fn charge(&mut self, bytes: usize) -> PyResult<()> {
        self.remaining = self.remaining.checked_sub(bytes).ok_or_else(|| {
            memory_budget_error(self.py, self.budget + (bytes - self.remaining), self.budget)
        })?;
        Ok(())
    }

    fn value(&mut self, depth: usize) -> Result<Bound<'py, PyAny>, DecodeError> {
        self.reader.checkpoint()?;
        self.charge(128)?;
        let py = self.py;
        Ok(match self.reader.peek() {
            Some(b'{') => {
                let (keys, empty) = self.reader.begin_object(self.workspace, depth)?;
                let dict = PyDict::new(py);
                if !empty {
                    loop {
                        let offset = self.reader.decode_object_key(self.workspace)?;
                        self.reader
                            .track_decoded_key(self.workspace, keys, offset)?;
                        self.charge(256 + 4 * self.workspace.string_scratch.len())?;
                        let key = PyString::from_bytes(py, &self.workspace.string_scratch)?;
                        self.reader.require_colon()?;
                        dict.set_item(key, self.value(depth + 1)?)?;
                        if self.reader.finish_object_member(self.workspace)? {
                            break;
                        }
                    }
                }
                self.workspace.close_object_keys(keys);
                dict.into_any()
            }
            Some(b'[') => {
                let empty = self.reader.begin_array(self.workspace, depth)?;
                let list = PyList::empty(py);
                if !empty {
                    loop {
                        list.append(self.value(depth + 1)?)?;
                        if self.reader.finish_array_item(self.workspace)? {
                            break;
                        }
                    }
                }
                list.into_any()
            }
            Some(b'"') => {
                if let Some(text) = self.reader.try_borrow_string() {
                    self.charge(4 * text.len())?;
                    PyString::new(py, text).into_any()
                } else {
                    let parsed = self.reader.parse_string(self.workspace, false)?;
                    if parsed.invalid_unicode.is_some() {
                        // Preserve the invalid Unicode kind for ordinary field
                        // diagnostics. Invalid strings can never reach output.
                        PyBytes::new(py, b"\xed\xa0\x80")
                            .call_method1("decode", ("utf-8", "surrogatepass"))?
                    } else {
                        self.charge(4 * self.workspace.string_scratch.len())?;
                        PyString::from_bytes(py, &self.workspace.string_scratch)?.into_any()
                    }
                }
            }
            Some(b'-' | b'0'..=b'9') => {
                let (token, kind) = self.reader.read_number()?;
                match kind {
                    JsonNumberKind::Integer => {
                        self.charge(token.len() * 2)?;
                        integer(py, token)?
                    }
                    JsonNumberKind::FractionOrExponent => {
                        let value = token
                            .parse::<f64>()
                            .map_err(|_| self.reader.syntax_error())?;
                        PyFloat::new(py, value).into_any()
                    }
                }
            }
            Some(b'n') => {
                self.reader.parse_literal(b"null")?;
                py.None().into_bound(py)
            }
            Some(b't' | b'f') => {
                let value = self.reader.peek() == Some(b't');
                self.reader
                    .parse_literal(if value { b"true" } else { b"false" })?;
                pyo3::types::PyBool::new(py, value).to_owned().into_any()
            }
            _ => return Err(self.reader.syntax_error().into()),
        })
    }
}

fn integer<'py>(py: Python<'py>, token: &str) -> PyResult<Bound<'py, PyAny>> {
    if let Ok(value) = token.parse::<i64>() {
        return Ok(PyInt::new(py, value).into_any());
    }
    let negative = token.starts_with('-');
    let digits = token.strip_prefix('-').unwrap_or(token);
    // The scanner has already checked syntax and bounded the token. Build
    // large integers in chunks so CPython's string digit limit cannot change
    // validation. All Python arithmetic here is on exact built-in integers.
    const DIGITS: usize = 18;
    let first = (digits.len() - 1) % DIGITS + 1;
    let (head, tail) = digits.split_at(first);
    let initial: u64 = head.parse().expect("validated integer digits");
    let mut value = PyInt::new(py, initial).into_any();
    let base = PyInt::new(py, 10_u64.pow(DIGITS as u32));
    for chunk in tail.as_bytes().chunks_exact(DIGITS) {
        let part = chunk
            .iter()
            .fold(0_u64, |n, digit| n * 10 + u64::from(digit - b'0'));
        value = value.mul(&base)?.add(PyInt::new(py, part))?;
    }
    if negative { value.neg() } else { Ok(value) }
}

fn limit(py: Python<'_>, name: &str, value: usize) -> PyErr {
    let error = NativeLimitExceededError::new_err(format!("{name} exceeded ({value})"));
    let _ = error.value(py).setattr("limit_name", name);
    let _ = error.value(py).setattr("limit", value);
    error
}

#[pyclass]
pub struct EmbeddedJsonParser {
    workspace: ReaderWorkspace,
}

#[pymethods]
impl EmbeddedJsonParser {
    #[new]
    fn new() -> PyResult<Self> {
        let workspace = ReaderWorkspace::try_new()
            .map_err(|error| pyo3::exceptions::PyMemoryError::new_err(error.to_string()))?;
        Ok(Self { workspace })
    }

    fn decode<'py>(
        &mut self,
        source: &Bound<'py, PyBytes>,
        budget: usize,
    ) -> PyResult<(bool, Bound<'py, PyAny>, usize)> {
        let py = source.py();
        let bytes = source.as_bytes();
        if bytes.len() > MAX_RECORD_BYTES {
            return Err(limit(py, "max_record_bytes", MAX_RECORD_BYTES));
        }
        let (planned, _) = embedded_json_workspace();
        if planned > budget {
            return Err(memory_budget_error(py, planned, budget));
        }
        let reserved = self.workspace.managed_bytes();
        if reserved > budget {
            return Err(memory_budget_error(py, reserved, budget));
        }
        let mut signal = None;
        let mut decoder = Decoder {
            py,
            reader: JsonReader::with_checkpoint(bytes, || match py.check_signals() {
                Ok(()) => true,
                Err(error) => {
                    signal = Some(error);
                    false
                }
            }),
            workspace: &mut self.workspace,
            remaining: budget - reserved,
            budget,
        };
        let result = (|| {
            decoder.reader.begin_embedded(decoder.workspace)?;
            let value = decoder.value(1)?;
            decoder.reader.finish_embedded()?;
            Ok(value)
        })();
        let charge = budget - decoder.remaining;
        match result {
            Ok(value) => Ok((true, value, charge)),
            Err(DecodeError::Reader(ReadError::Document { .. })) => {
                Ok((false, py.None().into_bound(py), charge))
            }
            Err(DecodeError::Reader(ReadError::Limit { name, value })) => {
                Err(limit(py, name, value))
            }
            Err(DecodeError::Reader(ReadError::CountOverflow)) => Err(
                crate::errors::NativeCountOverflowError::new_err("embedded JSON count overflow"),
            ),
            Err(DecodeError::Reader(ReadError::Interrupted)) => Err(signal.unwrap_or_else(|| {
                pyo3::exceptions::PyKeyboardInterrupt::new_err("embedded JSON interrupted")
            })),
            Err(DecodeError::Python(error)) => Err(error),
        }
    }
}
