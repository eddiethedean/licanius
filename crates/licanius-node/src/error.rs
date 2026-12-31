use licanius_core::{CoreError, SchemaComparisonError, nested_arrow::ScanError};

#[derive(Debug)]
pub struct Failure {
    pub code: &'static str,
    pub message: String,
}

pub type Result<T> = std::result::Result<T, Failure>;

pub fn fail(code: &'static str, message: impl Into<String>) -> Failure {
    Failure {
        code,
        message: message.into(),
    }
}

pub fn schema(message: &'static str) -> Failure {
    fail("invalid_contract", message)
}

pub fn input(message: &'static str) -> Failure {
    fail("invalid_ipc", message)
}

pub fn limit(name: &str, ceiling: usize) -> Failure {
    fail(
        "limit_exceeded",
        format!("{name} exceeds its limit of {ceiling}"),
    )
}

pub fn reserve(required: usize, budget: usize) -> Result<()> {
    if required > budget {
        return Err(CoreError::MemoryBudget {
            required_bytes: required,
            budget_bytes: budget,
        }
        .into());
    }
    Ok(())
}

impl From<CoreError> for Failure {
    fn from(error: CoreError) -> Self {
        let code = match error {
            CoreError::MemoryBudget { .. } | CoreError::Reservation(_) => "memory_budget",
            CoreError::WorkspaceOverflow | CoreError::InvalidOption(_) => "invalid_options",
            CoreError::BatchSchema(_) | CoreError::PhysicalType(_) => "invalid_ipc",
            CoreError::Limit(..) => "limit_exceeded",
            CoreError::CountOverflow(_) => "count_overflow",
            CoreError::Execution(_) => "execution",
        };
        fail(code, error.to_string())
    }
}

impl From<SchemaComparisonError> for Failure {
    fn from(error: SchemaComparisonError) -> Self {
        match error {
            SchemaComparisonError::Core(error) => error.into(),
            SchemaComparisonError::MemoryBudget {
                required_bytes,
                budget_bytes,
            } => CoreError::MemoryBudget {
                required_bytes,
                budget_bytes,
            }
            .into(),
        }
    }
}

impl From<ScanError> for Failure {
    fn from(error: ScanError) -> Self {
        match error {
            ScanError::Allocation(message) => fail("memory_budget", message),
            ScanError::Storage(message) => input(message),
            ScanError::Count(message) => fail("count_overflow", message),
            ScanError::Core(error) => error.into(),
            ScanError::Visits(n) => {
                fail("limit_exceeded", format!("maxLogicalVisits exceeded ({n})"))
            }
            ScanError::Interrupted => fail("execution", "validation was interrupted"),
        }
    }
}

impl From<Failure> for napi::Error {
    fn from(error: Failure) -> Self {
        // The private wrapper translates only these fixed codes into public errors.
        napi::Error::from_reason(format!("{}:{}", error.code, error.message))
    }
}
