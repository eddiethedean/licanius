use std::fmt;

/// A bounded shared operation could not be prepared or counted.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EngineError {
    CountOverflow(&'static str),
    WorkspaceOverflow,
    MemoryBudget {
        required_bytes: usize,
        budget_bytes: usize,
    },
    Execution(&'static str),
    Reservation(&'static str),
    InvalidOption(&'static str),
}

impl fmt::Display for EngineError {
    fn fmt(&self, output: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::CountOverflow(message)
            | Self::Reservation(message)
            | Self::Execution(message)
            | Self::InvalidOption(message) => output.write_str(message),
            Self::WorkspaceOverflow => output.write_str("workspace size overflow"),
            Self::MemoryBudget {
                required_bytes,
                budget_bytes,
            } => write!(
                output,
                "managed workspace requires {required_bytes} bytes; budget is {budget_bytes} bytes"
            ),
        }
    }
}

impl std::error::Error for EngineError {}
