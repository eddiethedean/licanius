//! Validate exact Python text and bytes through the stable ABI without caching UTF-8.
use licanius_engine::{EngineError, ErrorCode, PatternScratch, schema::CompiledField};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyString};

use crate::errors::NativeInvalidOptionError;

fn read_point(value: &Bound<'_, PyString>, index: usize) -> u32 {
    // SAFETY: the exact immutable str stays live and Python is attached.
    // Callers iterate over its code-point length, in the Py_ssize_t domain.
    unsafe { pyo3::ffi::PyUnicode_ReadChar(value.as_ptr(), index as pyo3::ffi::Py_ssize_t) }
}

/// Measure validated exact text without allocating or caching its UTF-8 encoding.
pub(crate) fn validated_utf8_bytes(value: &Bound<'_, PyString>) -> PyResult<u64> {
    let mut bytes = 0u64;
    for index in 0..value.as_any().len()? {
        let point = read_point(value, index);
        if point == u32::MAX {
            return Err(PyErr::fetch(value.py()));
        }
        let ch = char::from_u32(point).ok_or_else(|| {
            pyo3::exceptions::PyUnicodeError::new_err("invalid Unicode in validated output text")
        })?;
        bytes = bytes
            .checked_add(ch.len_utf8() as u64)
            .ok_or_else(|| pyo3::exceptions::PyOverflowError::new_err("UTF-8 length overflow"))?;
    }
    Ok(bytes)
}

// Inline UCS-4 storage avoids one stable-ABI read call per character on short
// strings without adding a separate allocation to the checked workspace.
pub const SHORT_TEXT_POINTS: usize = 128;

pub type TextScratch = UnicodeScratch<SHORT_TEXT_POINTS>;

pub struct UnicodeScratch<const POINTS: usize> {
    regex: PatternScratch,
    staging: Vec<u8>,
    unicode: [u32; POINTS],
}

impl<const POINTS: usize> Default for UnicodeScratch<POINTS> {
    fn default() -> Self {
        Self {
            regex: PatternScratch::default(),
            staging: Vec::new(),
            unicode: [0; POINTS],
        }
    }
}

impl<const POINTS: usize> UnicodeScratch<POINTS> {
    pub fn required_bytes(pattern_states: usize, staging_bytes: usize) -> Option<usize> {
        PatternScratch::required_bytes(pattern_states)?.checked_add(staging_bytes)
    }

    pub fn try_new(pattern_states: usize, staging_bytes: usize) -> Result<Self, EngineError> {
        let mut staging = Vec::new();
        staging
            .try_reserve_exact(staging_bytes)
            .map_err(|_| EngineError::Reservation("could not reserve UTF-8 staging"))?;
        Ok(Self {
            regex: PatternScratch::try_new(pattern_states)?,
            staging,
            unicode: [0; POINTS],
        })
    }

    pub fn bytes(&self) -> usize {
        self.regex.bytes() + self.staging.capacity()
    }

    pub fn validate(
        &mut self,
        value: &Bound<'_, PyAny>,
        field: CompiledField<'_>,
    ) -> PyResult<Option<ErrorCode>> {
        self.validate_measured(value, field, None)
    }

    /// Optionally report the UTF-8 size of valid text to the output builder.
    pub fn validate_measured(
        &mut self,
        value: &Bound<'_, PyAny>,
        field: CompiledField<'_>,
        size: Option<&mut Option<u64>>,
    ) -> PyResult<Option<ErrorCode>> {
        let rules = field.scalar_rules();
        if !field.spec().primitive.is_text() {
            let Ok(value) = value.cast_exact::<PyBytes>() else {
                return Ok(Some(ErrorCode::TypeMismatch));
            };
            return Ok(rules.and_then(|rules| rules.check_binary(value.as_bytes())));
        }
        let Ok(value) = value.cast_exact::<PyString>() else {
            return Ok(Some(ErrorCode::TypeMismatch));
        };
        let count = value.as_any().len()?;
        if (1..=POINTS).contains(&count) {
            let points = &mut self.unicode[..count];
            // SAFETY: the exact str stays live while attached to Python. The
            // code-point length matches this aligned, sufficiently large buffer.
            if unsafe {
                pyo3::ffi::PyUnicode_AsUCS4(value.as_ptr(), points.as_mut_ptr(), count as isize, 0)
            }
            .is_null()
            {
                return Err(PyErr::fetch(value.py()));
            }
            // Reduce the bounded UCS-4 block before taking the full Unicode path.
            let bytes = if points.iter().fold(0u32, |bits, &point| bits | point) < 128 {
                count as u64
            } else {
                let mut bytes = 0u64;
                for &point in points.iter() {
                    let Some(ch) = char::from_u32(point) else {
                        return Ok(Some(ErrorCode::InvalidUnicode));
                    };
                    bytes = bytes.checked_add(ch.len_utf8() as u64).ok_or_else(|| {
                        pyo3::exceptions::PyOverflowError::new_err("UTF-8 length overflow")
                    })?;
                }
                bytes
            };
            if let Some(slot) = size {
                *slot = Some(bytes);
            }
            let chars = || points.iter().copied().filter_map(char::from_u32);
            let Some(rules) = rules else {
                return Ok(None);
            };
            if let Some(code) = rules
                .check_text_prefix(chars(), count, bytes)
                .or_else(|| rules.check_text_size(bytes))
            {
                return Ok(Some(code));
            }
            if rules.staging_bytes() == 0 {
                return Ok(None);
            }
            self.staging.clear();
            for ch in chars() {
                self.staging
                    .extend_from_slice(ch.encode_utf8(&mut [0; 4]).as_bytes());
            }
            let text = std::str::from_utf8(&self.staging)
                .map_err(|error| pyo3::exceptions::PyUnicodeError::new_err(error.to_string()))?;
            return rules
                .check_text_tail(text, &mut self.regex)
                .map_err(|error| NativeInvalidOptionError::new_err(error.to_string()));
        }
        let read = |index| read_point(value, index);
        if rules.is_none() && size.is_none() {
            for index in 0..count {
                let point = read(index);
                if point == u32::MAX {
                    return Err(PyErr::fetch(value.py()));
                }
                if char::from_u32(point).is_none() {
                    return Ok(Some(ErrorCode::InvalidUnicode));
                }
            }
            return Ok(None);
        };
        let mut bytes = 0u64;
        for index in 0..count {
            let point = read(index);
            if point == u32::MAX {
                return Err(PyErr::fetch(value.py()));
            }
            let Some(ch) = char::from_u32(point) else {
                return Ok(Some(ErrorCode::InvalidUnicode));
            };
            // CPython's allocated storage bounds the length; use checked
            // arithmetic so this remains true even on a future representation.
            bytes = bytes.checked_add(ch.len_utf8() as u64).ok_or_else(|| {
                pyo3::exceptions::PyOverflowError::new_err("UTF-8 length overflow")
            })?;
        }
        if let Some(slot) = size {
            *slot = Some(bytes);
        }
        let Some(rules) = rules else {
            return Ok(None);
        };
        // The first pass verified every code point in this exact immutable string.
        let chars = (0..count).filter_map(|index| char::from_u32(read(index)));
        let code = rules
            .check_text_prefix(chars.clone(), count, bytes)
            .or_else(|| rules.check_text_size(bytes));
        if code.is_some() || rules.staging_bytes() == 0 {
            return Ok(code);
        }

        self.staging.clear();
        debug_assert!(bytes <= self.staging.capacity() as u64);
        for ch in chars {
            self.staging
                .extend_from_slice(ch.encode_utf8(&mut [0; 4]).as_bytes());
        }
        let value = std::str::from_utf8(&self.staging)
            .map_err(|error| pyo3::exceptions::PyUnicodeError::new_err(error.to_string()))?;
        rules
            .check_text_tail(value, &mut self.regex)
            .map_err(|error| NativeInvalidOptionError::new_err(error.to_string()))
    }
}
