//! Translate native failure kinds at the Python boundary.
use licanius_core::{CoreError, SchemaComparisonError};
use pyo3::prelude::*;

pub use licanius_pyo3::errors::*;

pub(crate) fn invalid_option(error: CoreError) -> PyErr {
    NativeInvalidOptionError::new_err(error.to_string())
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
        CoreError::Limit(name, limit) => {
            let err = NativeLimitExceededError::new_err(error.to_string());
            let _ = err.value(py).setattr("limit", limit);
            let _ = err.value(py).setattr("limit_name", name);
            err
        }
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
