//! Exact fixed-scale conversion. Validate the grammar and scale once,
//! then choose the representation needed by the destination.
use crate::ErrorCode;
use crate::exact::{DecimalRowCheck, ExactRules};
use arrow_buffer::i256;

/// The caller supplies 76 ASCII zeroes so an omitted fractional suffix
/// is already padded to the declared scale.
pub(super) fn decimal_digits<'a>(
    bytes: &[u8],
    precision: u8,
    scale: usize,
    storage: &'a mut [u8; 76],
) -> Result<(bool, &'a [u8]), ErrorCode> {
    let (negative, bytes) = match bytes {
        [b'-', rest @ ..] => (true, rest),
        [b'+', rest @ ..] => (false, rest),
        bytes => (false, bytes),
    };
    let point = bytes
        .iter()
        .position(|&byte| byte == b'.')
        .unwrap_or(bytes.len());
    let whole = &bytes[..point];
    let fraction = bytes.get(point.saturating_add(1)..).unwrap_or_default();
    if whole.is_empty()
        || (point != bytes.len() && fraction.is_empty())
        || !whole.iter().all(u8::is_ascii_digit)
        || !fraction.iter().all(u8::is_ascii_digit)
    {
        return Err(ErrorCode::InvalidToken);
    }
    // A nonzero integer part consumes one precision digit per place,
    // in addition to all scale places, even when the fraction is omitted.
    let whole = &whole[whole.iter().position(|&d| d != b'0').unwrap_or(whole.len())..];
    let len = whole.len() + scale;
    if len > usize::from(precision) {
        return Err(ErrorCode::OutOfRange);
    }
    let kept = fraction.len().min(scale);
    let digits = &mut storage[..len];
    digits[..whole.len()].copy_from_slice(whole);
    digits[whole.len()..whole.len() + kept].copy_from_slice(&fraction[..kept]);
    if fraction[kept..].iter().any(|&digit| digit != b'0') {
        return Err(
            if len == usize::from(precision) && digits.iter().all(|&digit| digit == b'9') {
                ErrorCode::OutOfRange
            } else {
                ErrorCode::PrecisionLoss
            },
        );
    }

    Ok((negative, digits))
}

pub(super) fn checked_coefficient(
    negative: bool,
    digits: &[u8],
    rules: &ExactRules,
) -> Result<i256, ErrorCode> {
    let value = coefficient(negative, digits);
    match rules.check_decimal(value) {
        Some(finding) => Err(finding.code),
        None => Ok(value),
    }
}

pub(super) fn coefficient(negative: bool, digits: &[u8]) -> i256 {
    const CHUNK_DIGITS: u32 = 19;
    const CHUNK_BASE: i256 = i256::from_i128(10_i128.pow(CHUNK_DIGITS));
    // Read the short leading group, then full groups of 19 digits.
    // Each group fits u64, and the assembled 76 digits fit signed i256.
    let groups = digits.rchunks_exact(CHUNK_DIGITS as usize);
    let mut coefficient = decimal_group(groups.remainder());
    for group in groups.rev() {
        coefficient = coefficient * CHUNK_BASE + decimal_group(group);
    }
    if negative { -coefficient } else { coefficient }
}

fn decimal_group(digits: &[u8]) -> i256 {
    let value = digits
        .iter()
        .fold(0_u64, |n, &d| n * 10 + u64::from(d - b'0'));
    i256::from_i128(i128::from(value))
}

/// Two checked digits per byte keep the host value within the existing
/// conversion slot. No source references survive validation.
#[derive(Clone, Copy)]
pub struct HostDecimal {
    pairs: [u8; 38],
    len: u8,
    negative: bool,
}

impl HostDecimal {
    pub(super) fn checked(
        negative: bool,
        digits: &[u8],
        rules: &ExactRules,
    ) -> Result<Self, ErrorCode> {
        // The normalized digits include any required trailing zeros. An
        // empty coefficient denotes zero at scale zero, including "-0".
        let negative = negative && digits.iter().any(|&d| d != b'0');
        match rules.decimal_row_check() {
            DecimalRowCheck::Nonnegative if negative => return Err(ErrorCode::LowerBound),
            DecimalRowCheck::MultipleOfFive
                if digits.last().is_some_and(|d| !matches!(d, b'0' | b'5')) =>
            {
                return Err(ErrorCode::NotMultipleOf);
            }
            DecimalRowCheck::Coefficient => {
                checked_coefficient(negative, digits, rules)?;
            }
            DecimalRowCheck::Domain
            | DecimalRowCheck::Nonnegative
            | DecimalRowCheck::MultipleOfFive => {}
        }
        Ok(Self::pack(digits, negative))
    }

    fn pack(digits: &[u8], negative: bool) -> Self {
        // ASCII digits have their numerical value in the low nibble.
        // With an odd length, the final unused low nibble stays zero.
        let mut pairs = [0; 38];
        let mut groups = digits.chunks_exact(2);
        for (out, pair) in pairs.iter_mut().zip(&mut groups) {
            *out = (pair[0] << 4) | (pair[1] & 15);
        }
        if let [last] = groups.remainder() {
            pairs[digits.len() / 2] = last << 4;
        }
        Self {
            pairs,
            len: digits.len() as u8,
            negative,
        }
    }

    /// Leave room before the digits for a sign, a leading zero and the point.
    pub fn fixed_point<'a>(&self, scale: i32, storage: &'a mut [u8; 79]) -> Option<&'a str> {
        let len = usize::from(self.len);
        let whole = len.checked_sub(usize::try_from(scale).ok()?)?;
        let mut start = 3;
        for (out, &pair) in storage[start..].chunks_exact_mut(2).zip(&self.pairs) {
            out[0] = b'0' + (pair >> 4);
            out[1] = b'0' + (pair & 15);
        }
        if scale != 0 {
            storage.copy_within(start..start + whole, start - 1);
            start -= 1;
            storage[start + whole] = b'.';
        }
        if whole == 0 {
            start -= 1;
            storage[start] = b'0';
        }
        if self.negative {
            start -= 1;
            storage[start] = b'-';
        }
        std::str::from_utf8(&storage[start..3 + len]).ok()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parse_decimal(bytes: &[u8], precision: u8, scale: usize) -> Result<i256, ErrorCode> {
        let mut storage = [b'0'; 76];
        let (negative, digits) = decimal_digits(bytes, precision, scale, &mut storage)?;
        Ok(coefficient(negative, digits))
    }

    #[test]
    fn packed_digits_round_trip_every_width_and_point_position() {
        let mut buf = [0; 79];
        assert_eq!(
            HostDecimal::pack(b"", false).fixed_point(0, &mut buf),
            Some("0")
        );
        for len in 1..=76 {
            let digits: String = "1234567890".chars().cycle().take(len).collect();
            let packed = HostDecimal::pack(digits.as_bytes(), true);
            for scale in 0..=len {
                let (whole, fraction) = digits.split_at(len - scale);
                let expected = match (whole, fraction) {
                    ("", _) => format!("-0.{fraction}"),
                    (_, "") => format!("-{whole}"),
                    _ => format!("-{whole}.{fraction}"),
                };
                assert_eq!(
                    packed.fixed_point(scale as i32, &mut buf),
                    Some(expected.as_str())
                );
            }
        }
    }

    #[test]
    fn decimal_chunks_keep_exact_digits_at_every_group_boundary() {
        for precision in [1, 18, 19, 20, 37, 38, 39, 56, 57, 58, 75, 76] {
            let coefficient: String = (0..precision).map(|i| char::from(b'1' + i % 9)).collect();
            for scale in [0, precision / 2, precision] {
                let (whole, fraction) = coefficient.split_at(usize::from(precision - scale));
                let text = match (whole, fraction) {
                    (_, "") => format!("-000{whole}"),
                    _ => format!("-000{whole}.{fraction}00"),
                };
                let expected = format!("-{coefficient}").parse::<i256>().unwrap();
                assert_eq!(
                    parse_decimal(text.as_bytes(), precision, usize::from(scale)),
                    Ok(expected)
                );
            }
        }
        assert_eq!(parse_decimal(b"0.991", 2, 2), Err(ErrorCode::OutOfRange));
        assert_eq!(parse_decimal(b"0.989", 2, 2), Err(ErrorCode::PrecisionLoss));
    }
}
