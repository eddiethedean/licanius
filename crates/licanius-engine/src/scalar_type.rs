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

    /// True when the payload length can vary between values.
    pub fn is_variable(self) -> bool {
        self.is_text() || matches!(self, Self::Binary | Self::LargeBinary | Self::BinaryView)
    }

    pub fn is_binary(self) -> bool {
        matches!(
            self,
            Self::Binary | Self::LargeBinary | Self::BinaryView | Self::FixedSizeBinary(_)
        )
    }

    pub fn supports_length_rules(self) -> bool {
        self.is_text() || self.is_binary()
    }

    pub fn requires_view_buffers(self) -> bool {
        matches!(self, Self::BinaryView | Self::Utf8View)
    }

    pub fn supports_encoding(self) -> bool {
        matches!(
            self,
            Self::UInt8
                | Self::UInt16
                | Self::UInt32
                | Self::UInt64
                | Self::Int8
                | Self::Int16
                | Self::Int32
                | Self::Int64
                | Self::Float32
                | Self::Float64
                | Self::Bool
        )
    }

    pub fn supports_text_conversion(self) -> bool {
        !self.arrow_only() && !self.supports_length_rules()
    }

    pub fn is_text(self) -> bool {
        matches!(self, Self::Utf8 | Self::LargeUtf8 | Self::Utf8View)
    }
}

#[cfg(test)]
mod tests {
    use super::ScalarType::*;

    #[test]
    fn binary_rules_are_independent_of_width_and_view_storage() {
        for ty in [
            Binary,
            LargeBinary,
            FixedSizeBinary(0),
            FixedSizeBinary(16),
            BinaryView,
        ] {
            assert!(ty.is_binary() && ty.supports_length_rules());
            assert_eq!(ty.is_variable(), !matches!(ty, FixedSizeBinary(_)));
            assert_eq!(ty.requires_view_buffers(), ty == BinaryView);
            assert!(!ty.supports_encoding() && !ty.supports_text_conversion());
        }
        assert!(Utf8View.requires_view_buffers() && !Utf8View.is_binary());
        assert!(!Float16.supports_encoding() && !Float16.supports_text_conversion());
        assert!(Int32.supports_encoding() && Int32.supports_text_conversion());
    }
}
