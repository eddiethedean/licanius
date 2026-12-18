//! Exact temporal, interval and decimal layout declarations.

use std::fmt;

use crate::ErrorCode;
use std::fmt::Write;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TimeUnit {
    Second,
    Millisecond,
    Microsecond,
    Nanosecond,
}

impl TimeUnit {
    fn parse(code: u8) -> Result<Self, &'static str> {
        match code {
            b's' => Ok(Self::Second),
            b'm' => Ok(Self::Millisecond),
            b'u' => Ok(Self::Microsecond),
            b'n' => Ok(Self::Nanosecond),
            _ => Err("invalid Arrow temporal unit"),
        }
    }

    pub fn ticks_per_second(self) -> i64 {
        match self {
            Self::Second => 1,
            Self::Millisecond => 1_000,
            Self::Microsecond => 1_000_000,
            Self::Nanosecond => 1_000_000_000,
        }
    }

    fn name(self) -> &'static str {
        match self {
            Self::Second => "s",
            Self::Millisecond => "ms",
            Self::Microsecond => "us",
            Self::Nanosecond => "ns",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum IntervalKind {
    YearMonth,
    DayTime,
    MonthDayNano,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExactKind {
    Date32,
    Date64,
    Time32(TimeUnit),
    Time64(TimeUnit),
    Timestamp(TimeUnit),
    Duration(TimeUnit),
    Interval(IntervalKind),
    Decimal {
        width: u8,
        precision: u8,
        scale: i32,
    },
}

impl ExactKind {
    pub fn stride(self) -> usize {
        match self {
            Self::Date32 | Self::Time32(_) | Self::Interval(IntervalKind::YearMonth) => 4,
            Self::Interval(IntervalKind::MonthDayNano) => 16,
            Self::Decimal { width, .. } => usize::from(width),
            _ => 8,
        }
    }

    pub fn alignment(self) -> usize {
        match self {
            Self::Interval(IntervalKind::DayTime) => 4,
            Self::Interval(IntervalKind::MonthDayNano) => 8,
            _ => self.stride().min(16),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ExactLayout<'a> {
    pub kind: ExactKind,
    pub zone: Option<&'a str>,
}

impl<'a> ExactLayout<'a> {
    /// Borrows the timezone exactly as exported and preserves scale as i32.
    pub fn parse(format: &'a str) -> Result<Option<Self>, &'static str> {
        use ExactKind::*;
        use IntervalKind::*;
        use TimeUnit::*;
        let mut zone = None;
        let kind = match format {
            "tdD" => Date32,
            "tdm" => Date64,
            "tts" => Time32(Second),
            "ttm" => Time32(Millisecond),
            "ttu" => Time64(Microsecond),
            "ttn" => Time64(Nanosecond),
            "tiM" => Interval(YearMonth),
            "tiD" => Interval(DayTime),
            "tin" => Interval(MonthDayNano),
            _ => match format.as_bytes() {
                [b't', b's', unit, b':', ..] => {
                    zone = format.get(4..).filter(|zone| !zone.is_empty());
                    Timestamp(TimeUnit::parse(*unit)?)
                }
                [b't', b'D', unit] => Duration(TimeUnit::parse(*unit)?),
                [b'd', b':', ..] => parse_decimal(&format[2..])?,
                [b't', ..] | [b'd', ..] => return Err("invalid Arrow temporal or decimal format"),
                _ => return Ok(None),
            },
        };
        Ok(Some(Self { kind, zone }))
    }
}

fn parse_decimal(parameters: &str) -> Result<ExactKind, &'static str> {
    const INVALID: &str = "invalid Arrow decimal format";
    // All supported parameter strings fit within this bound, even at i32::MIN.
    if parameters.len() > 24 {
        return Err(INVALID);
    }
    let mut parts = parameters.split(',');
    let precision = parts
        .next()
        .and_then(|part| part.parse::<u8>().ok())
        .ok_or(INVALID)?;
    let scale = parts
        .next()
        .and_then(|part| part.parse::<i32>().ok())
        .ok_or(INVALID)?;
    let (width, maximum) = match parts.next() {
        Some("32") => (4, 9),
        Some("64") => (8, 18),
        None | Some("128") => (16, 38),
        Some("256") => (32, 76),
        _ => return Err(INVALID),
    };
    if precision == 0 || precision > maximum || parts.next().is_some() {
        return Err(INVALID);
    }
    Ok(ExactKind::Decimal {
        width,
        precision,
        scale,
    })
}

impl fmt::Display for ExactLayout<'_> {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        use ExactKind::*;
        match self.kind {
            Date32 => out.write_str("Date32"),
            Date64 => out.write_str("Date64"),
            Time32(unit) => write!(out, "Time32({})", unit.name()),
            Time64(unit) => write!(out, "Time64({})", unit.name()),
            Duration(unit) => write!(out, "Duration({})", unit.name()),
            Timestamp(unit) => {
                write!(out, "Timestamp({}", unit.name())?;
                if let Some(zone) = self.zone {
                    out.write_str(", timezone=")?;
                    // Escaping is incremental and the diagnostic writer stops at its byte cap.
                    out.write_char('"')?;
                    for character in zone.chars() {
                        if character == '\\' || character == '"' || character.is_control() {
                            for escaped in character.escape_default() {
                                out.write_char(escaped)?;
                            }
                        } else {
                            out.write_char(character)?;
                        }
                    }
                    out.write_char('"')?;
                }
                out.write_str(")")
            }
            Interval(IntervalKind::YearMonth) => out.write_str("YearMonthInterval"),
            Interval(IntervalKind::DayTime) => out.write_str("DayTimeInterval"),
            Interval(IntervalKind::MonthDayNano) => out.write_str("MonthDayNanoInterval"),
            Decimal {
                width,
                precision,
                scale,
            } => {
                write!(out, "Decimal{}({precision}, {scale})", u16::from(width) * 8)
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn full_scale_and_optional_width_round_trip() {
        for (width, precision) in [(32u16, 9), (64, 18), (128, 38), (256, 76)] {
            for scale in [i32::MIN, -129, 0, 128, i32::MAX] {
                let format = format!("d:{precision},{scale},{width}");
                let layout = ExactLayout::parse(&format).unwrap().unwrap();
                assert_eq!(
                    layout.kind,
                    ExactKind::Decimal {
                        width: (width / 8) as u8,
                        precision,
                        scale
                    }
                );
            }
        }
        assert_eq!(
            ExactLayout::parse("d:38,256"),
            ExactLayout::parse("d:38,256,128")
        );
        assert_ne!(ExactLayout::parse("d:38,0"), ExactLayout::parse("d:38,256"));
        assert_eq!(
            ExactLayout::parse("tsn:+05:30").unwrap().unwrap().zone,
            Some("+05:30")
        );
    }

    #[test]
    fn malformed_formats_and_seeded_parser_inputs() {
        for invalid in [
            "d:",
            "d:1",
            "d:0,0,32",
            "d:10,0,32",
            "d:1,2147483648",
            "d:1,-2147483649",
            "d:1,,32",
            "d:1,1,16",
            "d:1,0,128,0",
            "d:1,0,",
            "td",
            "tDu:",
            "ttx",
            "tsn",
            "tsx:UTC",
        ] {
            assert!(ExactLayout::parse(invalid).is_err(), "{invalid}");
        }

        // Deterministic mutation of the valid prefix and parameter corpus.
        let mut state = 8001u64;
        let seeds = [
            b"d:76,2147483647,256".as_slice(),
            b"tsn:America/New_York",
            b"tdD",
            b"tin",
        ];
        for sequence in 0..8192 {
            let mut bytes = seeds[sequence % seeds.len()].to_vec();
            state = state.wrapping_mul(6364136223846793005).wrapping_add(1);
            let index = (state >> 32) as usize % bytes.len();
            bytes[index] = (state >> 16) as u8;
            if let Ok(format) = std::str::from_utf8(&bytes)
                && let Ok(Some(layout)) = ExactLayout::parse(format)
            {
                assert!([4, 8, 16, 32].contains(&layout.kind.stride()));
                assert!(layout.kind.stride().is_multiple_of(layout.kind.alignment()));
            }
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum Component {
    Months = 1,
    Days = 2,
    Milliseconds = 3,
    Nanoseconds = 4,
}

impl Component {
    pub fn from_tag(tag: u8) -> Option<Self> {
        match tag {
            1 => Some(Self::Months),
            2 => Some(Self::Days),
            3 => Some(Self::Milliseconds),
            4 => Some(Self::Nanoseconds),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Months => "months",
            Self::Days => "days",
            Self::Milliseconds => "milliseconds",
            Self::Nanoseconds => "nanoseconds",
        }
    }
}

impl IntervalKind {
    pub fn components(self) -> &'static [Component] {
        use Component::*;
        match self {
            Self::YearMonth => &[Months],
            Self::DayTime => &[Days, Milliseconds],
            Self::MonthDayNano => &[Months, Days, Nanoseconds],
        }
    }
}

#[derive(Clone, Copy)]
pub struct Finding {
    pub code: ErrorCode,
    pub component: Option<Component>,
}

impl From<ErrorCode> for Finding {
    fn from(code: ErrorCode) -> Self {
        Self {
            code,
            component: None,
        }
    }
}
