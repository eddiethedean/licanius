use std::fmt;

/// A bounded shared operation could not be prepared or counted.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EngineError {
    CountOverflow(&'static str),
    WorkspaceOverflow,
    Reservation(&'static str),
    InvalidOption(&'static str),
}

impl fmt::Display for EngineError {
    fn fmt(&self, output: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::CountOverflow(message)
            | Self::Reservation(message)
            | Self::InvalidOption(message) => output.write_str(message),
            Self::WorkspaceOverflow => output.write_str("workspace size overflow"),
        }
    }
}

impl std::error::Error for EngineError {}
