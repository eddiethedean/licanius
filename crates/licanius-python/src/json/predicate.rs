use std::{cmp::Ordering, convert::Infallible};

use licanius_core::CompiledSchema;
use licanius_core::predicate::{Operand, Reference, Truth, representation_failure};
use licanius_core::scalar_conversion::{
    JsonNumberKind, MAX_TEXT_TOKEN_CHARS, parse_json_number, parse_text_value,
};

#[derive(Clone, Copy, Default)]
pub(super) enum Captured {
    #[default]
    Missing,
    Null,
    Span(usize, usize),
}

pub(super) fn compare(
    source: &[u8],
    schema: &CompiledSchema,
    coerce: bool,
    operator: u8,
    a: (&Reference, Captured),
    b: (&Reference, Captured),
) -> Truth {
    let left = operand(source, schema, coerce, a);
    let right = operand(source, schema, coerce, b);
    match left.compare(right, operator, |a, b| {
        // Operand collection verified both decoded sequences, including
        // surrogate pairs. Compare without allocating decoded copies.
        Ok::<_, Infallible>(if Chars(a).eq(Chars(b)) {
            Ordering::Equal
        } else {
            Ordering::Less
        })
    }) {
        Ok(truth) => truth,
        Err(never) => match never {},
    }
}

fn operand<'a>(
    source: &'a [u8],
    schema: &CompiledSchema,
    coerce: bool,
    (reference, captured): (&Reference, Captured),
) -> Operand<&'a [u8]> {
    let bytes = match captured {
        Captured::Missing => return Operand::Unavailable,
        Captured::Null => return Operand::Null,
        Captured::Span(start, end) => &source[start..end],
    };
    let field = schema
        .field(reference.leaf)
        .expect("compiled predicate leaf");
    let primitive = field.spec().primitive;
    let exact = schema.exact_rules(reference.leaf);
    let scalar = match bytes.first() {
        Some(b'"') => {
            let Some(content) = bytes.get(1..bytes.len().saturating_sub(1)) else {
                return Operand::Unavailable;
            };
            let chars = Chars(content);
            if primitive.is_text() && exact.is_none() {
                return if chars.into_iter().all(|ch| ch.is_some()) {
                    Operand::Text(content)
                } else {
                    Operand::Unavailable
                };
            }
            if !coerce {
                return Operand::Unavailable;
            }
            let mut decoded = [0; MAX_TEXT_TOKEN_CHARS * 4];
            let mut length = 0;
            for (index, ch) in chars.enumerate() {
                let Some(ch) = ch.filter(|_| index < MAX_TEXT_TOKEN_CHARS) else {
                    return Operand::Unavailable;
                };
                length += ch.encode_utf8(&mut decoded[length..]).len();
            }
            let token = std::str::from_utf8(&decoded[..length]).expect("encoded Unicode scalars");
            if let Some(exact) = exact {
                return licanius_core::text_conversion::parse_predicate(token, exact, true)
                    .map_or(Operand::Unavailable, |value| Operand::Exact(value.into()));
            }
            parse_text_value(token, primitive)
        }
        Some(b't' | b'f') if exact.is_none() && primitive == licanius_core::PrimitiveType::Bool => {
            return Operand::Scalar(licanius_core::ScalarValue::Boolean(bytes == b"true"));
        }
        Some(b'-' | b'0'..=b'9') if exact.is_none() && super::is_numeric_or_bool(primitive) => {
            let token = std::str::from_utf8(bytes).expect("validated JSON number");
            let kind = if bytes.iter().any(|byte| matches!(byte, b'.' | b'e' | b'E')) {
                JsonNumberKind::FractionOrExponent
            } else {
                JsonNumberKind::Integer
            };
            parse_json_number(token, kind, primitive, coerce)
        }
        _ => return Operand::Unavailable,
    };
    scalar
        .ok()
        .filter(|&value| {
            !field
                .check_scalar(value)
                .is_some_and(representation_failure)
        })
        .map_or(Operand::Unavailable, Operand::Scalar)
}

// A borrowed, syntactically checked JSON string body. The reader reports
// document errors before a span is captured. Bad scalar Unicode remains an
// unavailable operand, just as it remains an ordinary leaf finding.
struct Chars<'a>(&'a [u8]);

impl Iterator for Chars<'_> {
    type Item = Option<char>;

    fn next(&mut self) -> Option<Self::Item> {
        let (&first, rest) = self.0.split_first()?;
        self.0 = rest;
        if first != b'\\' {
            if first.is_ascii() {
                return Some(Some(char::from(first)));
            }
            let width = first.leading_ones() as usize;
            let original = self.0;
            let Some((tail, rest)) = original.split_at_checked(width.saturating_sub(1)) else {
                self.0 = &[];
                return Some(None);
            };
            self.0 = rest;
            let mut bytes = [first; 4];
            let Some(target) = bytes.get_mut(1..width) else {
                return Some(None);
            };
            target.copy_from_slice(tail);
            return Some(
                std::str::from_utf8(&bytes[..width])
                    .ok()
                    .and_then(|value| value.chars().next()),
            );
        }
        let (&escaped, rest) = self.0.split_first()?;
        self.0 = rest;
        if escaped != b'u' {
            return Some(super::reader::simple_escape(escaped).map(char::from));
        }
        let Some(first) = self.hexadecimal() else {
            return Some(None);
        };
        if !(0xd800..=0xdbff).contains(&first) {
            return Some(char::from_u32(first));
        }
        let Some(rest) = self.0.strip_prefix(b"\\u") else {
            return Some(None);
        };
        self.0 = rest;
        let Some(second @ 0xdc00..=0xdfff) = self.hexadecimal() else {
            return Some(None);
        };
        Some(char::from_u32(
            0x10000 + ((first - 0xd800) << 10) + second - 0xdc00,
        ))
    }
}

impl Chars<'_> {
    fn hexadecimal(&mut self) -> Option<u32> {
        let (digits, rest) = self.0.split_at_checked(4)?;
        self.0 = rest;
        digits.iter().try_fold(0, |value, &digit| {
            Some(value * 16 + char::from(digit).to_digit(16)?)
        })
    }
}
