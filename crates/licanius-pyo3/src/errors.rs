//! Native exception classes and shared structured failures.
use licanius_engine::EngineError;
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

pub fn memory_budget_error(py: Python<'_>, required: usize, budget: usize) -> PyErr {
    let error = NativeMemoryBudgetError::new_err(format!(
        "managed workspace requires {required} bytes; budget is {budget} bytes"
    ));
    let _ = error.value(py).setattr("required_bytes", required);
    let _ = error.value(py).setattr("budget_bytes", budget);
    error
}

#[derive(Clone, Copy)]
pub enum InputLimit {
    Batches,
    LogicalVisits,
    OutputBytes,
    Rows,
}

impl InputLimit {
    pub fn exceeded(self, py: Python<'_>, limit: usize) -> PyErr {
        let name = match self {
            Self::LogicalVisits => "max_logical_visits",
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

pub fn map_engine_error(py: Python<'_>, error: EngineError, budget: usize) -> PyErr {
    match error {
        EngineError::CountOverflow(message) => NativeCountOverflowError::new_err(message),
        EngineError::InvalidOption(message) => NativeInvalidOptionError::new_err(message),
        EngineError::Execution(message) => NativeProducerError::new_err(message),
        EngineError::MemoryBudget {
            required_bytes,
            budget_bytes,
        } => memory_budget_error(py, required_bytes, budget_bytes),
        EngineError::WorkspaceOverflow | EngineError::Reservation(_) => {
            let error = NativeMemoryBudgetError::new_err(error.to_string());
            let _ = error.value(py).setattr("budget_bytes", budget);
            error
        }
    }
}

pub fn internal_error(message: &'static str) -> PyErr {
    NativeProducerError::new_err(message)
}
