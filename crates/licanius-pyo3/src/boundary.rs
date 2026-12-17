//! Shared bounds and interrupt translation for native Python scans.
use pyo3::prelude::*;

use crate::errors::NativeInvalidOptionError;

pub fn validate_count(count: usize) -> PyResult<()> {
    if count > u32::MAX as usize {
        return Err(NativeInvalidOptionError::new_err(
            "max_errors exceeds the supported u32 field and sample domain",
        ));
    }
    Ok(())
}

/// Briefly attach to check interrupts, preserving the exact Python exception
/// at the boundary while the native scan reports an interruption.
pub fn check_scan_signals(signal: &mut Option<PyErr>) -> bool {
    *signal = Python::attach(|py| py.check_signals().err());
    signal.is_none()
}

pub fn scan_signal_error(signal: Option<PyErr>) -> PyErr {
    signal.unwrap_or_else(|| pyo3::exceptions::PyKeyboardInterrupt::new_err(()))
}
