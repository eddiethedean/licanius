//! Translate native failure kinds at the Python boundary.
use licanius_core::{CoreError, SchemaComparisonError};
use pyo3::create_exception;
use pyo3::exceptions::{PyException, PyValueError};
use pyo3::prelude::*;

create_exception!(_native, NativeInvalidOptionError, PyValueError);
create_exception!(_native, NativeMemoryBudgetError, PyException);
create_exception!(_native, NativeUnsupportedInputError, PyException);
create_exception!(_native, NativeSchemaMismatchError, PyException);
create_exception!(_native, NativeProducerError, PyException);
create_exception!(_native, NativeCountOverflowError, PyException);
create_exception!(_native, NativeLimitExceededError, PyException);
create_exception!(_native, NativeSchemaError, PyException);
create_exception!(_native, NativeJsonDocumentError, PyValueError);

pub(crate) fn invalid_option(error: CoreError) -> PyErr {
    NativeInvalidOptionError::new_err(error.to_string())
}

pub(crate) fn memory_budget_error(py: Python<'_>, required: usize, budget: usize) -> PyErr {
    let error = NativeMemoryBudgetError::new_err(format!(
        "managed workspace requires {required} bytes; budget is {budget} bytes"
    ));
    let _ = error.value(py).setattr("required_bytes", required);
    let _ = error.value(py).setattr("budget_bytes", budget);
    error
}

#[derive(Clone, Copy)]
pub(crate) enum InputLimit {
    Batches,
    OutputBytes,
    Rows,
}

impl InputLimit {
    pub(crate) fn exceeded(self, py: Python<'_>, limit: usize) -> PyErr {
        let name = match self {
            Self::Batches => "max_batches",
            Self::OutputBytes => "max_output_bytes",
            Self::Rows => "max_rows",
        };
        let error = NativeLimitExceededError::new_err(format!("{name} exceeded ({limit})"));
        let _ = error.value(py).setattr("limit_name", name);
        let _ = error.value(py).setattr("limit", limit);
        error
    }
}

pub(crate) fn map_schema_error(
    py: Python<'_>,
    error: SchemaComparisonError,
    budget: usize,
) -> PyErr {
    match error {
        SchemaComparisonError::Core(error) => map_core_error(py, error, budget),
        SchemaComparisonError::MemoryBudget {
            required_bytes,
            budget_bytes,
        } => memory_budget_error(py, required_bytes, budget_bytes),
    }
}

pub(crate) fn map_core_error(py: Python<'_>, error: CoreError, budget: usize) -> PyErr {
    match error {
        CoreError::CountOverflow(message) => NativeCountOverflowError::new_err(message),
        CoreError::InvalidOption(message) => NativeInvalidOptionError::new_err(message),
        CoreError::BatchSchema(message) => NativeUnsupportedInputError::new_err(message),
        CoreError::MemoryBudget {
            required_bytes,
            budget_bytes,
        } => memory_budget_error(py, required_bytes, budget_bytes),
        CoreError::WorkspaceOverflow | CoreError::Reservation(_) => {
            let error = NativeMemoryBudgetError::new_err(error.to_string());
            let _ = error.value(py).setattr("budget_bytes", budget);
            error
        }
        CoreError::Execution(_) | CoreError::PhysicalType(_) => {
            NativeProducerError::new_err(error.to_string())
        }
    }
}

pub(crate) fn internal_error(message: &'static str) -> PyErr {
    NativeProducerError::new_err(message)
}
