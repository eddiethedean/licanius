//! Scalar value domains independent of source buffers and host types.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ScalarType {
    UInt8,
    UInt16,
    UInt32,
    UInt64,
    Int8,
    Int16,
    Int32,
    Int64,
    Null,
    Float16,
    BinaryView,
    Utf8View,
    FixedSizeBinary(i32),
    Float32,
    Float64,
    Bool,
    Utf8,
    LargeUtf8,
    Binary,
    LargeBinary,
}

impl ScalarType {
    pub fn parse(value: &str) -> Result<Self, String> {
        match value {
            "UInt8" => Ok(Self::UInt8),
            "UInt16" => Ok(Self::UInt16),
            "UInt32" => Ok(Self::UInt32),
            "UInt64" => Ok(Self::UInt64),
            "Int8" => Ok(Self::Int8),
            "Int16" => Ok(Self::Int16),
            "Int32" => Ok(Self::Int32),
            "Int64" => Ok(Self::Int64),
            "Null" => Ok(Self::Null),
            "Float16" => Ok(Self::Float16),
            "BinaryView" => Ok(Self::BinaryView),
            "Utf8View" => Ok(Self::Utf8View),
            s if let Some(width) = s.strip_prefix("FixedSizeBinary:") => width
                .parse::<i32>()
                .ok()
                .filter(|w| *w >= 0)
                .map(Self::FixedSizeBinary)
                .ok_or_else(|| "invalid byte width".into()),
            "Float32" => Ok(Self::Float32),
            "Float64" => Ok(Self::Float64),
            "Bool" => Ok(Self::Bool),
            "Utf8" => Ok(Self::Utf8),
            "LargeUtf8" => Ok(Self::LargeUtf8),
            "Binary" => Ok(Self::Binary),
            "LargeBinary" => Ok(Self::LargeBinary),
            _ => Err(format!("unsupported scalar type: {value}")),
        }
    }

    pub fn arrow_only(self) -> bool {
        matches!(
            self,
            Self::Null
                | Self::Float16
                | Self::FixedSizeBinary(_)
                | Self::BinaryView
                | Self::Utf8View
        )
    }

    pub fn is_variable(self) -> bool {
        self.is_text()
            || matches!(
                self,
                Self::Binary | Self::LargeBinary | Self::BinaryView | Self::FixedSizeBinary(_)
            )
    }

    pub fn is_text(self) -> bool {
        matches!(self, Self::Utf8 | Self::LargeUtf8 | Self::Utf8View)
    }
}
