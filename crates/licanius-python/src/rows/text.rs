//! Validate exact Python text and bytes through the stable ABI without caching UTF-8.
use licanius_core::{CompiledField, CompiledSchema, CoreError, ErrorCode, PatternScratch};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyString};

use crate::errors::invalid_option;

// Bulk reading pays off for short ruled strings. Both the UCS-4 input and
// its UTF-8 encoding fit in the schema's existing regex/format reservation.
const SHORT_TEXT_POINTS: usize = 64;

fn short_utf8<'a>(
    value: &Bound<'_, PyString>,
    count: usize,
    scratch: &'a mut [u8],
) -> PyResult<Option<&'a str>> {
    let (utf8, rest) = scratch.split_at_mut(4 * count);
    // SAFETY: all bit patterns are valid u32s and the scratch is exclusively
    // borrowed. The caller allows up to align_of::<u32>() - 1 bytes of padding.
    let (_, aligned, _) = unsafe { rest.align_to_mut::<u32>() };
    let points = &mut aligned[..count];
    // SAFETY: the exact str stays live while attached to Python. The caller
    // supplied its code-point length and the aligned output needs no terminator.
    if unsafe {
        pyo3::ffi::PyUnicode_AsUCS4(value.as_ptr(), points.as_mut_ptr(), count as isize, 0)
    }
    .is_null()
    {
        return Err(PyErr::fetch(value.py()));
    }
    let mut written = 0;
    for &point in points.iter() {
        let Some(ch) = char::from_u32(point) else {
            return Ok(None);
        };
        written += ch.encode_utf8(&mut utf8[written..]).len();
    }
    Ok(Some(
        std::str::from_utf8(&utf8[..written]).expect("encoded Unicode scalars"),
    ))
}

#[derive(Default)]
pub(super) struct TextScratch {
    regex: PatternScratch,
    staging: Vec<u8>,
}

impl TextScratch {
    pub(super) fn required_bytes(schema: &CompiledSchema) -> Option<usize> {
        PatternScratch::required_bytes(schema.max_pattern_states())?
            .checked_add(schema.max_staging_bytes())
    }

    pub(super) fn try_new(schema: &CompiledSchema) -> Result<Self, CoreError> {
        let mut staging = Vec::new();
        staging
            .try_reserve_exact(schema.max_staging_bytes())
            .map_err(|_| CoreError::Reservation("could not reserve row UTF-8 staging"))?;
        Ok(Self {
            regex: PatternScratch::try_new(schema.max_pattern_states())?,
            staging,
        })
    }

    pub(super) fn bytes(&self) -> usize {
        self.regex.bytes() + self.staging.capacity()
    }

    pub(super) fn validate(
        &mut self,
        value: &Bound<'_, PyAny>,
        field: CompiledField<'_>,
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
        if let Some(rules) = rules
            && (1..=SHORT_TEXT_POINTS).contains(&count)
            && rules.staging_bytes() != 0
        {
            let needed = 2 * size_of::<u32>() * count + align_of::<u32>() - 1;
            if needed <= self.staging.capacity() {
                if self.staging.len() < needed {
                    self.staging.resize(needed, 0);
                }
                let Some(text) = short_utf8(value, count, &mut self.staging[..needed])? else {
                    return Ok(Some(ErrorCode::InvalidUnicode));
                };
                if let Some(code) = rules.check_text_prefix(text.chars(), count, text.len() as u64)
                {
                    return Ok(Some(code));
                }
                return rules
                    .check_text_tail(text, &mut self.regex)
                    .map_err(invalid_option);
            }
        }
        let read = |index| {
            // SAFETY: the exact immutable str stays live and the interpreter is
            // attached. Every index comes from 0..len(), in the Py_ssize_t domain.
            unsafe { pyo3::ffi::PyUnicode_ReadChar(value.as_ptr(), index as pyo3::ffi::Py_ssize_t) }
        };
        let Some(rules) = rules else {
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
        let chars =
            (0..count).map(|index| char::from_u32(read(index)).expect("verified Unicode scalar"));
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
        let value = std::str::from_utf8(&self.staging).expect("only encoded Unicode scalars");
        rules
            .check_text_tail(value, &mut self.regex)
            .map_err(invalid_option)
    }
}
