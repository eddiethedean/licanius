//! One byte budget and escaping policy for nested diagnostic paths.

use std::fmt::Write as _;

use pyo3::prelude::*;
use pyo3::types::{PyInt, PyString, PyTuple};

use licanius_engine::nested::{CapturedName, MAX_SCHEMA_DEPTH, PATH_BYTES, Segment};
const MARKER: &str = "…";

#[derive(Clone, Copy)]
enum Part<'a> {
    Name(&'a str, bool),
    Index(usize),
}

fn ordinary_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= PATH_BYTES
        && name
            .chars()
            .enumerate()
            .all(|(i, ch)| ch == '_' || ch.is_alphabetic() || (i > 0 && ch.is_alphanumeric()))
}

fn escaped_width(ch: char) -> usize {
    match ch {
        '"' | '\\' | '\n' | '\r' | '\t' | '\u{08}' | '\u{0c}' => 2,
        ch if ch.is_control() => 6,
        ch => ch.len_utf8(),
    }
}

fn escape(character: char, buffer: &mut String) {
    match character {
        '"' => buffer.push_str(r#"\""#),
        '\\' => buffer.push_str(r"\\"),
        '\n' => buffer.push_str(r"\n"),
        '\r' => buffer.push_str(r"\r"),
        '\t' => buffer.push_str(r"\t"),
        '\u{08}' => buffer.push_str(r"\b"),
        '\u{0c}' => buffer.push_str(r"\f"),
        ch if ch.is_control() => {
            let _ = write!(buffer, r"\u{:04x}", u32::from(ch));
        }
        ch => buffer.push(ch),
    }
}

fn write_path<'a>(
    parts: impl Iterator<Item = Part<'a>>,
    limit: usize,
    mut retain: impl FnMut(Part<'a>),
) -> (String, bool) {
    let mut output = String::with_capacity(PATH_BYTES + 24);
    for part in parts {
        let start = output.len();
        match part {
            Part::Index(index) => {
                let _ = write!(output, "[{index}]");
                if output.len() > limit {
                    output.truncate(start);
                    return (output, true);
                }
                retain(part);
            }
            Part::Name(name, truncated) => {
                let ordinary = ordinary_name(name);
                let suffix = if ordinary {
                    if start != 0 {
                        output.push('.');
                    }
                    ""
                } else {
                    output.push_str("[\"");
                    "\"]"
                };
                if output.len() + suffix.len() > limit {
                    output.truncate(start);
                    return (output, true);
                }
                let mut end = 0;
                for (index, ch) in name.char_indices() {
                    let before = output.len();
                    escape(ch, &mut output);
                    if output.len() + suffix.len() > limit {
                        output.truncate(before);
                        break;
                    }
                    end = index + ch.len_utf8();
                }
                let shortened = truncated || end != name.len();
                if shortened && end == 0 {
                    output.truncate(start);
                    return (output, true);
                }
                output.push_str(suffix);
                retain(Part::Name(&name[..end], false));
                if shortened {
                    return (output, true);
                }
            }
        }
    }
    (output, false)
}

/// Keep only the prefix that fits the same escaped display budget as an issue path.
pub fn capability_path<'a>(names: impl Iterator<Item = &'a str>) -> Vec<String> {
    let mut path = Vec::new();
    write_path(
        names.map(|name| Part::Name(name, false)),
        PATH_BYTES,
        |part| {
            if let Part::Name(name, _) = part {
                path.push(name.to_owned());
            }
        },
    );
    path
}

pub fn path_to_tuple<'a, 'py>(
    py: Python<'py>,
    segments: &[Segment],
    field_name: impl Fn(u32) -> &'a str,
    extra: Option<&'a CapturedName>,
) -> PyResult<(Bound<'py, PyTuple>, bool)> {
    let parts = segments.iter().filter_map(|segment| match *segment {
        Segment::Field(id) => Some(Part::Name(field_name(id), false)),
        Segment::Index(index) => Some(Part::Index(index)),
        Segment::Extra => extra.map(|name| {
            let text = name.display();
            let truncated = name.truncated();
            let prefix = if truncated {
                &text[..text.len() - MARKER.len()]
            } else {
                text
            };
            Part::Name(prefix, truncated)
        }),
        Segment::Empty => None,
    });
    let missing_extra =
        extra.is_some() && !segments.iter().any(|part| matches!(part, Segment::Extra));
    let (_, truncated) = write_path(parts.clone(), PATH_BYTES, |_| {});
    let truncated = truncated || missing_extra;
    let limit = if truncated {
        PATH_BYTES - MARKER.len()
    } else {
        PATH_BYTES
    };
    let mut values = Vec::new();
    let (_, _) = write_path(parts, limit, |part| values.push(part));
    let objects = values
        .into_iter()
        .map(|part| match part {
            Part::Name(name, _) => Ok(PyString::new(py, name).into_any()),
            Part::Index(index) => index
                .into_pyobject(py)
                .map(Bound::into_any)
                .map_err(PyErr::from),
        })
        .collect::<PyResult<Vec<_>>>()?;
    Ok((PyTuple::new(py, objects)?, truncated))
}

fn path_parts<'a>(objects: &'a [Bound<'_, PyAny>]) -> PyResult<Vec<Part<'a>>> {
    let mut parts = Vec::with_capacity(objects.len());
    for segment in objects {
        if let Ok(name) = segment.cast_exact::<PyString>() {
            parts.push(Part::Name(name.to_str()?, false));
        } else {
            parts.push(Part::Index(segment.cast_exact::<PyInt>()?.extract()?));
        }
    }
    Ok(parts)
}

/// Check typed segments and their escaped width, including a truncation marker when needed.
pub(crate) fn path_fits(path: &Bound<'_, PyTuple>, truncated: bool) -> bool {
    if path.len() > MAX_SCHEMA_DEPTH {
        return false;
    }
    let limit = PATH_BYTES - if truncated { MARKER.len() } else { 0 };
    let mut bytes = 0;
    for item in path.iter_borrowed() {
        if let Ok(name) = item.cast_exact::<PyString>() {
            let Ok(name) = name.to_str() else {
                return false;
            };
            if name.len() > PATH_BYTES {
                return false;
            }
            if ordinary_name(name) {
                bytes += name.len() + usize::from(bytes != 0);
            } else {
                bytes += 4 + name.chars().map(escaped_width).sum::<usize>();
            }
        } else if let Some(index) = item
            .cast_exact::<PyInt>()
            .ok()
            .and_then(|value| value.extract::<usize>().ok())
            .filter(|index| *index <= isize::MAX as usize)
        {
            bytes += 3 + index.checked_ilog10().unwrap_or(0) as usize;
        } else {
            return false;
        }
        if bytes > limit {
            return false;
        }
    }
    true
}

#[pyfunction]
pub fn capability_path_fits(path: &Bound<'_, PyTuple>) -> bool {
    path_fits(path, false)
}

#[pyfunction]
pub fn render_issue_path(path: &Bound<'_, PyTuple>, truncated: bool) -> PyResult<String> {
    // Native paths contain at most 16 segments. Bound the work for manually
    // built or deserialized issue instances too.
    let objects: Vec<_> = path.iter().take(PATH_BYTES).collect();
    let parts = path_parts(&objects)?;
    let truncated = truncated || path.len() > parts.len();
    let (mut display, clipped) = write_path(parts.iter().copied(), PATH_BYTES, |_| {});
    if truncated || clipped {
        display = write_path(parts.into_iter(), PATH_BYTES - MARKER.len(), |_| {}).0;
        display.push_str(MARKER);
    }
    Ok(display)
}
