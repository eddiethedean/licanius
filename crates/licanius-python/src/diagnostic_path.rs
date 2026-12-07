//! One byte budget and escaping policy for nested diagnostic paths.

use std::fmt::Write as _;

use licanius_core::BoundedText;
use pyo3::prelude::*;
use pyo3::types::{PyInt, PyString, PyTuple};

pub(crate) const PATH_BYTES: usize = 256;
const MARKER: &str = "…";

#[derive(Clone, Copy, Default)]
pub(crate) enum Segment {
    #[default]
    Empty,
    Field(u32),
    Index(usize),
    Extra,
}

#[derive(Clone)]
pub(crate) struct CapturedName {
    text: BoundedText<PATH_BYTES>,
    truncated: bool,
}

impl CapturedName {
    pub(crate) fn new(text: &str) -> Self {
        Self {
            text: BoundedText::new(text),
            truncated: text.len() > PATH_BYTES,
        }
    }

    pub(crate) fn display(&self) -> &str {
        self.text.as_str()
    }

    fn part(&self) -> Part<'_> {
        let text = self.display();
        let prefix = if self.truncated {
            &text[..text.len() - MARKER.len()]
        } else {
            text
        };
        Part::Name(prefix, self.truncated)
    }
}

#[derive(Clone, Copy)]
enum Part<'a> {
    Name(&'a str, bool),
    Index(usize),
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
                let ordinary = !name.is_empty()
                    && name.len() <= PATH_BYTES
                    && name.chars().enumerate().all(|(i, ch)| {
                        ch == '_' || ch.is_alphabetic() || (i > 0 && ch.is_alphanumeric())
                    });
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

pub(crate) fn path_to_tuple<'a, 'py>(
    py: Python<'py>,
    segments: &[Segment],
    field_name: impl Fn(u32) -> &'a str,
    extra: Option<&'a CapturedName>,
) -> PyResult<(Bound<'py, PyTuple>, bool)> {
    let parts = segments.iter().filter_map(|segment| match *segment {
        Segment::Field(id) => Some(Part::Name(field_name(id), false)),
        Segment::Index(index) => Some(Part::Index(index)),
        Segment::Extra => extra.map(CapturedName::part),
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

#[pyfunction]
pub(crate) fn render_issue_path(path: &Bound<'_, PyTuple>, truncated: bool) -> PyResult<String> {
    // Native paths contain at most 16 segments. Bound the work for manually
    // built or deserialized issue instances too.
    let mut parts = Vec::new();
    let objects: Vec<_> = path.iter().take(PATH_BYTES).collect();
    for segment in &objects {
        if let Ok(name) = segment.cast_exact::<PyString>() {
            parts.push(Part::Name(name.to_str()?, false));
        } else {
            parts.push(Part::Index(segment.cast_exact::<PyInt>()?.extract()?));
        }
    }
    let truncated = truncated || path.len() > parts.len();
    let (mut display, clipped) = write_path(parts.iter().copied(), PATH_BYTES, |_| {});
    if truncated || clipped {
        display = write_path(parts.into_iter(), PATH_BYTES - MARKER.len(), |_| {}).0;
        display.push_str(MARKER);
    }
    Ok(display)
}
