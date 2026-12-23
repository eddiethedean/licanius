//! Strict numeric scans for the exact list and tuple columns in the flat reader.

use super::scalar::{NumericRange, check_f64, check_i64};
use crate::NativeProducerError;
#[cfg(not(Py_GIL_DISABLED))]
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::{PyList, PyTuple};

pub(super) const MIN_ROWS: usize = 64;
pub(super) const CHECK_INTERVAL: usize = 1024;

impl NumericRange {
    /// Skip canonical values that pass the prepared range. The caller checks
    /// every miss through the general path, including nullable and overflow cases.
    pub(super) fn valid_prefix(
        self,
        column: &Bound<'_, PyAny>,
        start: usize,
        end: usize,
    ) -> PyResult<usize> {
        // Resolve the numeric and sequence types before the per-item loop.
        macro_rules! scan {
            ($sequence:expr, $get:ident, $accept:ident, $lo:expr, $hi:expr) => {{
                let sequence = $sequence;
                let py = sequence.py();
                for row in start..end {
                    if row.is_multiple_of(CHECK_INTERVAL) {
                        py.check_signals()?;
                    }
                    #[cfg(not(Py_GIL_DISABLED))]
                    // SAFETY: the caller holds the exact sequence under the
                    // GIL. It may have changed during check_signals, so use
                    // checked access. The predicate reads only an exact
                    // built-in number and cannot run Python or release the GIL.
                    let finding = unsafe {
                        let item = ffi::$get(sequence.as_ptr(), row as ffi::Py_ssize_t);
                        if item.is_null() {
                            drop(PyErr::fetch(py));
                            return Err(changed_length());
                        }
                        $accept(&pyo3::Borrowed::from_ptr(py, item), $lo, $hi)
                    };
                    #[cfg(Py_GIL_DISABLED)]
                    let finding = {
                        let item = sequence.get_item(row).map_err(|_| changed_length())?;
                        $accept(&item, $lo, $hi)
                    };
                    if finding.is_some() {
                        return Ok(row);
                    }
                }
                Ok(end)
            }};
        }

        macro_rules! scan_sequence {
            ($sequence:expr, $get:ident) => {
                match self {
                    Self::I64(lo, hi) => scan!($sequence, $get, check_i64, lo, hi),
                    Self::F64(lo, hi) => scan!($sequence, $get, check_f64, lo, hi),
                }
            };
        }

        if let Ok(list) = column.cast_exact::<PyList>() {
            scan_sequence!(list, PyList_GetItem)
        } else {
            let tuple = column.cast_exact::<PyTuple>()?;
            scan_sequence!(tuple, PyTuple_GetItem)
        }
    }
}

#[cold]
fn changed_length() -> PyErr {
    NativeProducerError::new_err("bound column changed length during the pass")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn checked_access_reports_a_shortened_column() {
        Python::initialize();
        Python::attach(|py| {
            let column = PyList::new(py, [0, 1]).unwrap();
            let bound_length = column.len();
            column.del_item(1).unwrap();

            let result = NumericRange::I64(0, 1).valid_prefix(column.as_any(), 0, bound_length);
            assert!(
                result
                    .unwrap_err()
                    .is_instance_of::<NativeProducerError>(py)
            );
            assert!(PyErr::take(py).is_none());
        });
    }
}
