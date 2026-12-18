//! Admit exact rule inputs before copying them out of Python.
use licanius_engine::exact_rules::{ExactRules, IntervalDeclaration, OrderedDeclaration};
use pyo3::exceptions::{PyMemoryError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyInt, PyList, PyTuple};

use crate::scalar_declarations::{InputBudget, literal};

type ExactDeclaration = (
    String,
    Option<OrderedDeclaration>,
    Option<IntervalDeclaration>,
);

pub fn compile<R: From<ExactRules>>(
    inputs: &Bound<'_, PyList>,
    fields: usize,
    budget: &mut InputBudget,
) -> PyResult<Vec<Option<Box<R>>>> {
    if inputs.len() != fields {
        return Err(PyValueError::new_err(
            "exact rule count must match declared fields",
        ));
    }
    // Charge the entire declaration table, including empty slots, even though
    // we lower one declaration at a time into the separately budgeted plan.
    budget.charge(fields.checked_mul(size_of::<Option<ExactDeclaration>>()))?;
    let mut prepared = Vec::new();
    prepared
        .try_reserve_exact(fields)
        .map_err(|_| PyMemoryError::new_err("could not reserve exact scalar rules"))?;
    for input in inputs.iter() {
        if input.is_none() {
            prepared.push(None);
            continue;
        }
        let args = tuple(&input, 3)?;
        let format = literal(&args.get_item(0)?, budget)?;
        let ordered = optional(&args.get_item(1)?, budget, ordered)?;
        let interval = optional(&args.get_item(2)?, budget, interval)?;
        let rule = ExactRules::new(format, ordered, interval).map_err(PyValueError::new_err)?;
        prepared.push(Some(Box::new(R::from(rule))));
    }
    Ok(prepared)
}

fn tuple<'a, 'py>(value: &'a Bound<'py, PyAny>, len: usize) -> PyResult<&'a Bound<'py, PyTuple>> {
    let args = value.cast_exact::<PyTuple>()?;
    if args.len() != len {
        return Err(PyValueError::new_err("invalid exact rule declaration"));
    }
    Ok(args)
}

fn optional<T>(
    value: &Bound<'_, PyAny>,
    budget: &mut InputBudget,
    parse: impl FnOnce(&Bound<'_, PyAny>, &mut InputBudget) -> PyResult<T>,
) -> PyResult<Option<T>> {
    if value.is_none() {
        Ok(None)
    } else {
        parse(value, budget).map(Some)
    }
}

fn items<T>(
    values: &Bound<'_, PyAny>,
    limit: usize,
    budget: &mut InputBudget,
    parse: impl Fn(&Bound<'_, PyAny>, &mut InputBudget) -> PyResult<T>,
) -> PyResult<Vec<T>> {
    let values = values.cast_exact::<PyTuple>()?;
    if values.len() > limit {
        return Err(PyValueError::new_err("too many exact rule operands"));
    }
    budget.charge(values.len().checked_mul(size_of::<T>()))?;
    let mut result = Vec::new();
    result
        .try_reserve_exact(values.len())
        .map_err(|_| PyMemoryError::new_err("could not reserve exact rule operands"))?;
    budget.charge((result.capacity() - values.len()).checked_mul(size_of::<T>()))?;
    for value in values.iter() {
        result.push(parse(&value, budget)?);
    }
    Ok(result)
}

fn ordered(value: &Bound<'_, PyAny>, budget: &mut InputBudget) -> PyResult<OrderedDeclaration> {
    let args = tuple(value, 6)?;
    let mut operand = |index| optional(&args.get_item(index)?, budget, literal);
    Ok((
        operand(0)?,
        operand(1)?,
        operand(2)?,
        operand(3)?,
        operand(4)?,
        items(&args.get_item(5)?, 4096, budget, literal)?,
    ))
}

fn parts(value: &Bound<'_, PyAny>, budget: &mut InputBudget) -> PyResult<Vec<i64>> {
    items(value, 3, budget, |part, _| {
        part.cast_exact::<PyInt>()?.extract()
    })
}

fn interval(value: &Bound<'_, PyAny>, budget: &mut InputBudget) -> PyResult<IntervalDeclaration> {
    let args = tuple(value, 4)?;
    Ok((
        optional(&args.get_item(0)?, budget, parts)?,
        optional(&args.get_item(1)?, budget, parts)?,
        items(&args.get_item(2)?, 4096, budget, parts)?,
        items(&args.get_item(3)?, 3, budget, |component, budget| {
            let args = tuple(component, 2)?;
            Ok((
                literal(&args.get_item(0)?, budget)?,
                ordered(&args.get_item(1)?, budget)?,
            ))
        })?,
    ))
}
