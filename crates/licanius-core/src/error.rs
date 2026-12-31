use std::fmt;

use crate::PrimitiveType;

/// Failure kinds shared by planning, validation, and the Python adapter.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CoreError {
    Limit(&'static str, usize),
    CountOverflow(&'static str),
    WorkspaceOverflow,
    MemoryBudget {
        required_bytes: usize,
        budget_bytes: usize,
    },
    Reservation(&'static str),
    InvalidOption(&'static str),
    BatchSchema(&'static str),
    Execution(&'static str),
    PhysicalType(PrimitiveType),
}

impl fmt::Display for CoreError {
    fn fmt(&self, output: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Limit(name, limit) => write!(output, "{name} exceeded ({limit})"),
            Self::CountOverflow(message)
            | Self::Reservation(message)
            | Self::InvalidOption(message)
            | Self::BatchSchema(message)
            | Self::Execution(message) => output.write_str(message),
            Self::WorkspaceOverflow => output.write_str("workspace size overflow"),
            Self::MemoryBudget {
                required_bytes,
                budget_bytes,
            } => write!(
                output,
                "managed workspace requires {required_bytes} bytes; budget is {budget_bytes} bytes"
            ),
            Self::PhysicalType(primitive) => {
                write!(output, "physical {primitive:?} array downcast failed")
            }
        }
    }
}

impl std::error::Error for CoreError {}

impl CoreError {
    pub(crate) fn from_engine(error: licanius_engine::EngineError) -> Self {
        use licanius_engine::EngineError;
        match error {
            EngineError::CountOverflow(message) => Self::CountOverflow(message),
            EngineError::Execution(message) => Self::Execution(message),
            EngineError::MemoryBudget {
                required_bytes,
                budget_bytes,
            } => Self::MemoryBudget {
                required_bytes,
                budget_bytes,
            },
            EngineError::WorkspaceOverflow => Self::WorkspaceOverflow,
            EngineError::Reservation(message) => Self::Reservation(message),
            EngineError::InvalidOption(message) => Self::InvalidOption(message),
        }
    }
}
