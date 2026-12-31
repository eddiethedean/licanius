//! Convert bounded native findings into immutable public data in the JS wrapper.
use std::collections::BTreeMap;

use licanius_core::{
    BoundedText, CoreError, SchemaIssueCode, SchemaReport, dataset, nested::Segment,
};
use napi::bindgen_prelude::{BigInt, Either, Uint32Array};
use napi_derive::napi;

use crate::{
    Options,
    contract::{Contract, Unsupported},
    error::Result,
};

pub type PathPart = Either<String, u32>;

#[napi(object)]
pub struct Issue {
    pub row: Option<BigInt>,
    pub field_index: Option<u32>,
    pub field: Option<String>,
    pub code: String,
    pub scope: String,
    pub path: Vec<PathPart>,
    pub path_truncated: bool,
    pub component: Option<String>,
    pub rule_id: Option<String>,
    pub source_index: Option<u32>,
    pub source_name: Option<String>,
    pub expected_type: Option<String>,
    pub actual_type: Option<String>,
}

#[napi(object)]
pub struct FailureCount {
    pub field_index: Option<u32>,
    pub field: Option<String>,
    pub code: String,
    pub count: BigInt,
}

#[napi(object)]
pub struct UnsupportedReason {
    pub feature: String,
    pub path: Vec<PathPart>,
    pub path_truncated: bool,
}

#[napi(object)]
pub struct Report {
    pub simd_backends: Vec<String>,
    pub output: Option<napi::bindgen_prelude::Buffer>,
    pub rows_examined: BigInt,
    pub error_count: Option<BigInt>,
    pub stage: Option<String>,
    pub errors: Vec<Issue>,
    // Private record transport. When present, errors holds templates and
    // each pair here identifies a row and its template in report order.
    pub issue_refs: Option<Uint32Array>,
    pub failure_summary: Option<Vec<FailureCount>>,
    pub unsupported: Option<UnsupportedReason>,
    pub managed_bytes: f64,
    pub effective_workers: u32,
    pub borrowed_buffer_bytes: Option<f64>,
    pub copied_buffer_bytes: Option<f64>,
    pub copied_ipc_bytes: f64,
    pub alignment_copy_upper_bound_bytes: f64,
    pub decoder_peak_upper_bound_bytes: f64,
}

impl Report {
    pub fn unsupported(reason: &Unsupported) -> Self {
        let (path, path_truncated) =
            bounded_path(reason.path.iter().map(|name| Either::A(name.as_str())));
        Self {
            rows_examined: 0u64.into(),
            error_count: None,
            stage: None,
            errors: Vec::new(),
            output: None,
            simd_backends: Vec::new(),
            issue_refs: None,
            failure_summary: None,
            unsupported: Some(UnsupportedReason {
                feature: reason.feature.to_owned(),
                path,
                path_truncated,
            }),
            managed_bytes: 0.0,
            effective_workers: 0,
            borrowed_buffer_bytes: None,
            copied_buffer_bytes: None,
            copied_ipc_bytes: 0.0,
            alignment_copy_upper_bound_bytes: 0.0,
            decoder_peak_upper_bound_bytes: 0.0,
        }
    }

    pub(crate) fn data(rows: u64, count: u64, summarize: bool, managed: usize) -> Self {
        Self {
            rows_examined: rows.into(),
            error_count: Some(count.into()),
            stage: Some("data".to_owned()),
            errors: Vec::new(),
            output: None,
            simd_backends: Vec::new(),
            issue_refs: None,
            failure_summary: summarize.then(Vec::new),
            unsupported: None,
            managed_bytes: managed as f64,
            effective_workers: u32::from(rows != 0),
            borrowed_buffer_bytes: None,
            copied_buffer_bytes: None,
            copied_ipc_bytes: 0.0,
            alignment_copy_upper_bound_bytes: 0.0,
            decoder_peak_upper_bound_bytes: 0.0,
        }
    }

    pub(crate) fn metadata(
        schema: &Contract,
        report: SchemaReport,
        options: Options,
        managed: usize,
    ) -> Result<Self> {
        let mut result = Self::data(0, report.issue_count, options.summarize, managed);
        result.stage = Some("metadata".to_owned());
        if options.summarize {
            result.failure_summary = Some(summary(
                schema,
                report.issues.iter().map(|issue| {
                    (
                        issue.declaration_index.map(|i| i as usize),
                        issue.code.as_str(),
                        1,
                    )
                }),
            )?);
        }
        for issue in report.issues.into_iter().take(options.max_errors) {
            let mut sample = Issue::new(
                schema,
                None,
                issue.declaration_index,
                issue.code.as_str(),
                "schema",
            );
            sample.source_index = issue.source_index;
            sample.source_name = (issue.code != SchemaIssueCode::MissingField)
                .then(|| issue.name.as_str().to_owned());
            sample.expected_type = issue.expected_type.map(|value| value.as_str().to_owned());
            sample.actual_type = issue.actual_type.map(|value| value.as_str().to_owned());
            result.errors.push(sample);
        }
        Ok(result)
    }
}

impl Issue {
    pub fn new(
        contract: &Contract,
        row: Option<u64>,
        field_index: Option<u32>,
        code: &str,
        scope: &str,
    ) -> Self {
        let name = field_index.map(|index| contract.bindings.fields[index as usize].name.as_str());
        let (path, path_truncated) = bounded_path(name.into_iter().map(Either::A));
        Self {
            row: row.map(BigInt::from),
            field_index,
            field: name.map(display_name),
            code: code.to_owned(),
            scope: scope.to_owned(),
            path,
            path_truncated,
            component: None,
            rule_id: None,
            source_index: None,
            source_name: None,
            expected_type: None,
            actual_type: None,
        }
    }

    pub fn nested(&mut self, tree: &licanius_core::nested::NestedSchema, path: &[Segment]) {
        (self.path, self.path_truncated) =
            bounded_path(path.iter().filter_map(|part| match part {
                Segment::Field(id) => Some(Either::A(tree.name(*id))),
                Segment::Index(index) => Some(Either::B(*index as u32)),
                _ => None,
            }));
    }
}

fn display_name(name: &str) -> String {
    BoundedText::<256>::new(name).as_str().to_owned()
}

pub(crate) fn bounded_path<'a>(
    parts: impl Iterator<Item = Either<&'a str, u32>> + Clone,
) -> (Vec<PathPart>, bool) {
    fn attempt<'a>(
        parts: impl Iterator<Item = Either<&'a str, u32>>,
        mut available: usize,
    ) -> (Vec<PathPart>, bool) {
        let mut path = Vec::new();
        for part in parts {
            match part {
                Either::A(name) => {
                    let ordinary = !name.is_empty()
                        && name.len() <= 256
                        && name.bytes().enumerate().all(|(index, ch)| {
                            ch.is_ascii_alphabetic()
                                || ch == b'_'
                                || (index > 0 && ch.is_ascii_digit())
                        });
                    let overhead = if ordinary {
                        usize::from(!path.is_empty())
                    } else {
                        4
                    };
                    if overhead > available {
                        return (path, true);
                    }
                    available -= overhead;
                    let mut length = 0;
                    for character in name.chars() {
                        let width = match character {
                            '\r' | '\n' | '\t' | '\u{8}' | '\u{c}' | '"' | '\\' => 2,
                            ch if ch.is_control() => 6,
                            ch => ch.len_utf8(),
                        };
                        if width > available {
                            if length != 0 {
                                path.push(Either::A(name[..length].to_owned()));
                            }
                            return (path, true);
                        }
                        available -= width;
                        length += character.len_utf8();
                    }
                    path.push(Either::A(name.to_owned()));
                }
                Either::B(index) => {
                    let width = index.checked_ilog10().unwrap_or(0) as usize + 3;
                    if width > available {
                        return (path, true);
                    }
                    available -= width;
                    path.push(Either::B(index));
                }
            }
        }
        (path, false)
    }
    let path = attempt(parts.clone(), 256);
    if path.1 { attempt(parts, 253) } else { path }
}

pub fn summary<'a>(
    contract: &Contract,
    entries: impl Iterator<Item = (Option<usize>, &'a str, u64)>,
) -> Result<Vec<FailureCount>> {
    let mut counts = BTreeMap::new();
    for (field, code, count) in entries {
        let total = counts
            .entry((field.unwrap_or(usize::MAX), code))
            .or_insert(0u64);
        *total = total
            .checked_add(count)
            .ok_or(CoreError::CountOverflow("failure summary count overflow"))?;
    }
    Ok(counts
        .into_iter()
        .map(|((index, code), count)| {
            let field = contract
                .bindings
                .fields
                .get(index)
                .map(|field| display_name(&field.name));
            FailureCount {
                field_index: field.as_ref().map(|_| index as u32),
                field,
                code: code.to_owned(),
                count: count.into(),
            }
        })
        .collect())
}

pub fn merge_dataset(
    contract: &Contract,
    mut ordinary: Vec<Issue>,
    dataset: &dataset::Workspace,
    cap: usize,
) -> Vec<Issue> {
    let mut samples = dataset.samples.iter().peekable();
    let plan = contract.schema.dataset().expect("reserved dataset plan");
    let mut merged = Vec::with_capacity(cap.min(ordinary.len() + samples.len()));
    let convert = |sample: &dataset::Sample| {
        let mut issue = Issue::new(
            contract,
            Some(sample.row),
            sample.field.map(|n| n as u32),
            sample.code.as_str(),
            "dataset",
        );
        issue.rule_id = Some(plan.id(sample.rule).to_owned());
        issue
    };
    for issue in ordinary.drain(..) {
        let row = issue.row.as_ref().expect("data sample row").get_u64().1;
        while merged.len() < cap && samples.peek().is_some_and(|sample| sample.row < row) {
            merged.push(convert(samples.next().unwrap()));
        }
        if merged.len() == cap {
            break;
        }
        merged.push(issue);
    }
    merged.extend(samples.take(cap - merged.len()).map(convert));
    merged
}
