//! Thin PyO3 adapter. All C Data ownership transitions live in this crate.
use licanius_pyo3::{diagnostic_path, exact_declarations, scalar_declarations};
use pyo3::prelude::*;

mod arrow;
mod dispatch;
mod errors;
mod json;
mod native_schema;
mod nested_schema;
mod protocol;
mod reports;
mod rich_text;
#[path = "../../licanius-records/src/rows/mod.rs"]
mod rows;

mod row_engine {
    #[cfg(test)]
    pub(crate) use crate::dispatch::predicate_tests::{count_python_key, count_python_operand};
    pub use arrow_buffer::i256 as DecimalCoefficient;
    pub use licanius_core::*;

    pub fn legacy_interval_type(
        py: pyo3::Python<'_>,
        index: usize,
    ) -> pyo3::PyResult<pyo3::Py<pyo3::PyAny>> {
        use pyo3::types::PyAnyMethods;
        let name = [
            "YearMonthInterval",
            "DayTimeInterval",
            "MonthDayNanoInterval",
        ][index];
        Ok(py.import("licanius._exact")?.getattr(name)?.unbind())
    }

    pub fn decimal_coefficient_from_small(value: i128) -> DecimalCoefficient {
        DecimalCoefficient::from_i128(value)
    }

    pub fn prepared_rules(schema: &CompiledSchema) -> impl Iterator<Item = PreparedRule> + '_ {
        schema.prepared_rules().iter().copied()
    }

    pub fn scalar_operand<T>(
        field: CompiledField<'_>,
        value: ScalarValue,
    ) -> predicate::Operand<T> {
        predicate::Operand::scalar(field, value)
    }
}

use errors::{
    NativeCountOverflowError, NativeInvalidOptionError, NativeJsonDocumentError,
    NativeLimitExceededError, NativeMemoryBudgetError, NativeProducerError, NativeSchemaError,
    NativeSchemaMismatchError, NativeUnsupportedInputError,
};
use native_schema::NativeSchema;

pub(crate) fn validate_count(count: usize) -> PyResult<()> {
    if count > u32::MAX as usize {
        return Err(NativeInvalidOptionError::new_err(
            "max_errors exceeds the supported u32 field and sample domain",
        ));
    }
    Ok(())
}

/// Briefly attach to check interrupts, preserving the exact Python exception
/// at the boundary while the native scan reports an interruption.
fn check_scan_signals(signal: &mut Option<PyErr>) -> bool {
    *signal = Python::attach(|py| py.check_signals().err());
    signal.is_none()
}

fn scan_signal_error(signal: Option<PyErr>) -> PyErr {
    signal.unwrap_or_else(|| pyo3::exceptions::PyKeyboardInterrupt::new_err(()))
}

#[pymodule]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<NativeSchema>()?;
    module.add_function(wrap_pyfunction!(
        licanius_pyo3::checker::check_schema_description,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(
        diagnostic_path::render_issue_path,
        module
    )?)?;
    module.add(
        "NativeInvalidOptionError",
        module.py().get_type::<NativeInvalidOptionError>(),
    )?;
    module.add(
        "NativeMemoryBudgetError",
        module.py().get_type::<NativeMemoryBudgetError>(),
    )?;
    module.add(
        "NativeUnsupportedInputError",
        module.py().get_type::<NativeUnsupportedInputError>(),
    )?;
    module.add(
        "NativeSchemaMismatchError",
        module.py().get_type::<NativeSchemaMismatchError>(),
    )?;
    module.add(
        "NativeProducerError",
        module.py().get_type::<NativeProducerError>(),
    )?;
    module.add(
        "NativeCountOverflowError",
        module.py().get_type::<NativeCountOverflowError>(),
    )?;
    module.add(
        "NativeLimitExceededError",
        module.py().get_type::<NativeLimitExceededError>(),
    )?;
    module.add(
        "NativeSchemaError",
        module.py().get_type::<NativeSchemaError>(),
    )?;
    module.add(
        "NativeJsonDocumentError",
        module.py().get_type::<NativeJsonDocumentError>(),
    )?;
    module.add("SAMPLE_BYTES", licanius_core::SAMPLE_BYTES)?;
    module.add("REPORT_FIXED_BYTES", licanius_core::REPORT_FIXED_BYTES)?;
    module.add("FIELD_VIEW_BYTES", licanius_core::FIELD_VIEW_BYTES)?;
    Ok(())
}
