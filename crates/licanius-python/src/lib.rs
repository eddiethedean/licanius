//! Thin PyO3 adapter. All C Data ownership transitions live in this crate.
use licanius_pyo3::diagnostic_path;
use pyo3::prelude::*;

macro_rules! arrow_text_module {
    () => {
        pub(super) mod text;
    };
}

#[path = "../../licanius-arrow/src/arrow/mod.rs"]
mod arrow;
#[path = "../../licanius-arrow/src/arrow_report.rs"]
mod arrow_report;
#[path = "../../licanius-arrow/src/schema.rs"]
mod arrow_schema;
mod dispatch;
#[path = "../../licanius-arrow/src/errors.rs"]
mod errors;
#[path = "../../licanius-json/src/json/mod.rs"]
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
    pub(crate) use crate::dispatch::predicate_tests::{
        count_json_operand, count_json_text, count_python_key, count_python_operand,
    };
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

    #[cfg(test)]
    pub fn test_schema(fields: Vec<FieldSpec>) -> Result<CompiledSchema, String> {
        CompiledSchema::new(fields)
    }

    #[cfg(test)]
    pub fn test_nested(
        root: std::sync::Arc<nested::Node>,
        names: Vec<String>,
        schema: &CompiledSchema,
    ) -> Result<nested::NestedSchema, CoreError> {
        nested::NestedSchema::new(root, names, schema)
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

use licanius_pyo3::boundary::{check_scan_signals, scan_signal_error, validate_count};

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
