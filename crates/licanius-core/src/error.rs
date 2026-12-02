use std::fmt;

use crate::PrimitiveType;

/// Failure kinds shared by planning, validation, and the Python adapter.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CoreError {
    CountOverflow(&'static str),
    WorkspaceOverflow,
    Reservation(&'static str),
    InvalidOption(&'static str),
    Execution(&'static str),
    PhysicalType(PrimitiveType),
}

impl fmt::Display for CoreError {
    fn fmt(&self, output: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::CountOverflow(message)
            | Self::Reservation(message)
            | Self::InvalidOption(message)
            | Self::Execution(message) => output.write_str(message),
            Self::WorkspaceOverflow => output.write_str("workspace size overflow"),
            Self::PhysicalType(primitive) => {
                write!(output, "physical {primitive:?} array downcast failed")
            }
        }
    }
}

impl std::error::Error for CoreError {}
