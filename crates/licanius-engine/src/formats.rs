//! The bounded ASCII syntax subsets defined by the phase 0.5 contract.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StringFormat {
    Email,
    Url,
    Uuid,
}

impl StringFormat {
    /// Maximum input length for the bounded syntax check.
    pub fn max_bytes(self) -> usize {
        match self {
            Self::Email => 254,
            Self::Url => 8192,
            Self::Uuid => 36,
        }
    }

    /// Check the supported bounded ASCII syntax of the selected format.
    pub fn matches(self, value: &str) -> bool {
        if value.len() > self.max_bytes() || !value.is_ascii() {
            return false;
        }
        match self {
            Self::Email => email(value),
            Self::Url => url(value),
            Self::Uuid => uuid(value.as_bytes()),
        }
    }
}

fn dns_name(value: &str) -> bool {
    value.len() <= 253
        && value
            .rsplit('.')
            .next()
            .is_some_and(|label| label.bytes().any(|b| b.is_ascii_alphabetic()))
        && value.split('.').all(|label| {
            let label = label.as_bytes();
            label.len() <= 63
                && label.first().is_some_and(u8::is_ascii_alphanumeric)
                && label.last().is_some_and(u8::is_ascii_alphanumeric)
                && label
                    .iter()
                    .all(|&b| b.is_ascii_alphanumeric() || b == b'-')
        })
}

fn email(value: &str) -> bool {
    let Some((local, domain)) = value.split_once('@') else {
        return false;
    };
    local.len() <= 64
        && domain.contains('.')
        && dns_name(domain)
        && local.split('.').all(|atom| {
            !atom.is_empty()
                && atom
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"!#$%&'*+-/=?^_`{|}~".contains(&b))
        })
}

fn decimal(value: &str, max_digits: usize) -> Option<u16> {
    if value.is_empty() || value.len() > max_digits || !value.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    value.parse().ok()
}

fn ipv4(value: &str) -> bool {
    let mut octets = value.split('.');
    (0..4).all(|_| {
        octets.next().is_some_and(|part| {
            !(part.starts_with('0') && part.len() > 1) && decimal(part, 3).is_some_and(|n| n <= 255)
        })
    }) && octets.next().is_none()
}

fn url(value: &str) -> bool {
    let Some((scheme, rest)) = value.split_once("://") else {
        return false;
    };
    if !scheme.eq_ignore_ascii_case("http") && !scheme.eq_ignore_ascii_case("https") {
        return false;
    }
    let end = rest.find(['/', '?', '#']).unwrap_or(rest.len());
    let (authority, tail) = rest.split_at(end);
    let host = if let Some((host, port)) = authority.split_once(':') {
        if decimal(port, 5).is_none_or(|n| n == 0) {
            return false;
        }
        host
    } else {
        authority
    };
    if !(dns_name(host) || ipv4(host)) {
        return false;
    }

    let (head, fragment) = tail.split_once('#').unwrap_or((tail, ""));
    let (path, query) = head.split_once('?').unwrap_or((head, ""));
    uri_part(path, false) && uri_part(query, true) && uri_part(fragment, true)
}

fn uri_part(value: &str, question_mark: bool) -> bool {
    let mut bytes = value.bytes();
    while let Some(byte) = bytes.next() {
        if byte == b'%' {
            if !(0..2).all(|_| bytes.next().is_some_and(|b| b.is_ascii_hexdigit())) {
                return false;
            }
        } else if !(byte.is_ascii_alphanumeric()
            || b"-._~!$&'()*+,;=:@/".contains(&byte)
            || (question_mark && byte == b'?'))
        {
            return false;
        }
    }
    true
}

fn uuid(bytes: &[u8]) -> bool {
    bytes.len() == 36
        && bytes.iter().enumerate().all(|(index, &byte)| match index {
            8 | 13 | 18 | 23 => byte == b'-',
            _ => byte.is_ascii_hexdigit(),
        })
}
