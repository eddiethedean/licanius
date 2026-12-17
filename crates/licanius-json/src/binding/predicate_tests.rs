use std::cell::RefCell;

use pyo3::types::{PyBytes, PyString, PyTuple};

use super::*;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
struct Work {
    json_operands: usize,
    json_text_bytes: usize,
    reorders: usize,
    descendants_reordered: usize,
}

thread_local! {
    static WORK: RefCell<Work> = RefCell::new(Work::default());
}

pub(crate) fn count_json_operand() {
    WORK.with_borrow_mut(|work| work.json_operands += 1);
}

pub(crate) fn count_json_text(bytes: usize) {
    WORK.with_borrow_mut(|work| work.json_text_bytes += bytes);
}

pub(crate) fn count_reorder(descendants: usize) {
    WORK.with_borrow_mut(|work| {
        work.reorders += 1;
        work.descendants_reordered += descendants;
    });
}

const WIDTH: usize = 256;
const RULES: usize = 128;
const CAP: usize = 300;

fn schema(py: Python<'_>, names: &[String], distinct: bool) -> PyResult<JsonPlan> {
    let declarations = names
        .iter()
        .map(|name| {
            (
                PyString::new(py, name).unbind(),
                "Int64".into(),
                false,
                Some(("0".into(), true)),
                None,
                Vec::new(),
            )
        })
        .collect();
    let children = PyTuple::new(
        py,
        names
            .iter()
            .enumerate()
            .map(|(i, name)| (name, ("scalar", i))),
    )?;
    let parent = PyTuple::new(py, [("inner", ("struct", children))])?;
    let tree = ("struct", parent).into_pyobject(py)?;
    let path = |name: &str| vec![PyString::new(py, "inner"), PyString::new(py, name)];
    let predicates = (0..RULES)
        .map(|i| {
            let left = if distinct { i * 2 } else { WIDTH - 2 };
            (
                PyString::new(py, &format!("r{i}")),
                Vec::new(),
                false,
                vec![(4, 0, path(&names[left]), path(&names[left + 1]))],
            )
        })
        .collect();
    JsonPlan::new(
        py,
        declarations,
        None,
        None,
        Some(tree.as_any()),
        None,
        Some(predicates),
    )
}

fn assert_report(py: Python<'_>, report: &Py<PyDict>) -> PyResult<()> {
    let report = report.bind(py);
    let count = report
        .get_item("error_count")?
        .unwrap()
        .extract::<usize>()?;
    assert_eq!(count, WIDTH + RULES);
    let errors = report.get_item("errors")?.unwrap().cast_into::<PyList>()?;
    assert_eq!(errors.len(), CAP);
    Ok(())
}

#[test]
fn json_capture_lookups_scale_with_visited_fields() -> PyResult<()> {
    Python::initialize();
    Python::attach(|py| {
        let names: Vec<_> = (0..WIDTH).map(|i| format!("f{i}")).collect();
        // Reversed keys exercise the same capture path during member replay.
        let fields: Vec<_> = names
            .iter()
            .rev()
            .map(|name| format!(r#""{name}":-1"#))
            .collect();
        let input = format!(r#"[{{"inner":{{{}}}}}]"#, fields.join(","));
        let source = PyBytes::new(py, input.as_bytes());
        for distinct in [false, true] {
            let schema = schema(py, &names, distinct)?;
            WORK.take();
            // Exclude hashes used to build the compiled index.
            licanius_engine::predicate::capture_index_test::take_hash_count();
            let report = schema.validate_json(source.as_any(), CAP, usize::MAX, None, false)?;
            assert_eq!(
                licanius_engine::predicate::capture_index_test::take_hash_count(),
                WIDTH + 1,
                "one capture-index hash per visited field (distinct={distinct})"
            );
            assert_report(py, &report)?;
            assert_eq!(
                WORK.take(),
                Work {
                    json_operands: if distinct { WIDTH } else { 2 },
                    reorders: 1,
                    descendants_reordered: CAP - RULES,
                    ..Work::default()
                }
            );
        }
        Ok(())
    })
}

#[test]
fn json_checks_long_text_once_when_compared_repeatedly_with_null() -> PyResult<()> {
    Python::initialize();
    Python::attach(|py| {
        let fields = ["a", "b"]
            .into_iter()
            .map(|name| {
                (
                    PyString::new(py, name).unbind(),
                    "Utf8".into(),
                    true,
                    None,
                    None,
                    Vec::new(),
                )
            })
            .collect();
        let rules = (0..RULES)
            .map(|i| {
                (
                    PyString::new(py, &format!("r{i}")),
                    Vec::new(),
                    true,
                    vec![(
                        0,
                        0,
                        vec![PyString::new(py, "a")],
                        vec![PyString::new(py, "b")],
                    )],
                )
            })
            .collect();
        let schema = JsonPlan::new(py, fields, None, None, None, None, Some(rules))?;
        let body = "x".repeat(240_000);
        let input = format!(r#"[{{"a":"{body}","b":null}}]"#);
        WORK.take();
        let report = schema.validate_json(
            PyBytes::new(py, input.as_bytes()).as_any(),
            0,
            usize::MAX,
            None,
            false,
        )?;
        assert_eq!(
            report
                .bind(py)
                .get_item("error_count")?
                .unwrap()
                .extract::<usize>()?,
            RULES
        );
        assert_eq!(WORK.take().json_text_bytes, body.len());
        Ok(())
    })
}
