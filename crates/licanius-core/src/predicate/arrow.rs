use std::{cmp::Ordering, mem::size_of};

use arrow_array::{Array, ArrayRef, StructArray};

use crate::arrow_layout::Values;
use crate::exact::ExactArrowView;
use crate::{CompiledSchema, CoreError, PrimitiveType, ScalarValue};

use super::{Operand, Reference, Scope, Truth};

// Keep only canonical scalars and availability in the reusable allocation.
type Slot = Option<Operand<()>>;

#[derive(Default)]
pub(crate) struct Operands(Vec<Slot>);

impl Operands {
    fn count(schema: &CompiledSchema) -> usize {
        let (row, item) = schema
            .predicates()
            .map_or((0, 0), super::Plan::host_operand_slots);
        row.max(item)
    }

    pub(crate) fn required_bytes(schema: &CompiledSchema) -> Option<usize> {
        Self::count(schema).checked_mul(size_of::<Slot>())
    }

    pub(crate) fn try_new(schema: &CompiledSchema) -> Result<Self, CoreError> {
        let count = Self::count(schema);
        let mut slots = Vec::new();
        slots
            .try_reserve_exact(count)
            .map_err(|_| CoreError::Reservation("could not reserve Arrow predicate operands"))?;
        slots.resize(count, None);
        Ok(Self(slots))
    }

    pub(crate) fn reset(&mut self, scope: &Scope) {
        self.0[..scope.references().len()].fill(None);
    }
}

pub(crate) struct Row<'a> {
    pub(crate) views: &'a crate::byte_views::ViewBuffers,
    pub(crate) columns: &'a [ArrayRef],
    pub(crate) schema: &'a CompiledSchema,
    pub(crate) index: usize,
    pub(crate) mapped: &'a [Option<PrimitiveType>],
}

impl Row<'_> {
    fn operand(&self, reference: &Reference, validate: bool) -> Result<Operand<&[u8]>, CoreError> {
        let mut columns = self.columns;
        let mut steps = reference.steps.iter().peekable();
        while let Some(step) = steps.next() {
            let array = columns
                .get(step.index)
                .ok_or(CoreError::BatchSchema("predicate column is absent"))?
                .as_ref();
            if self.index >= array.len() {
                return Err(CoreError::BatchSchema(
                    "predicate column does not cover the logical row",
                ));
            }
            if array.is_null(self.index) {
                return Ok(if step.nullable {
                    Operand::Null
                } else {
                    Operand::Unavailable
                });
            }
            if steps.peek().is_some() {
                columns = array
                    .as_any()
                    .downcast_ref::<StructArray>()
                    .ok_or(CoreError::BatchSchema("predicate expected a struct"))?
                    .columns();
            } else {
                return self.scalar(reference.leaf, array, validate);
            }
        }
        Err(CoreError::Execution(
            "compiled predicate has an empty operand path",
        ))
    }

    fn scalar<'a>(
        &'a self,
        leaf: usize,
        array: &'a dyn Array,
        validate: bool,
    ) -> Result<Operand<&'a [u8]>, CoreError> {
        let exact = self.schema.exact_rules(leaf);
        let field = self.schema.field(leaf).expect("compiled predicate leaf");
        let primitive = field.spec().primitive;
        if self.mapped.get(leaf).is_some_and(Option::is_some) {
            let text = crate::execution::text::text_at(array, self.index, self.views.get(array))?;
            return Ok(if let Some(exact) = exact {
                crate::text_conversion::parse_predicate(text, exact, false)
                    .map_or(Operand::Unavailable, |value| Operand::Exact(value.into()))
            } else {
                crate::scalar_conversion::parse_text_value(text, primitive)
                    .map_or(Operand::Unavailable, |value| Operand::scalar(field, value))
            });
        }
        if let Some(exact) = exact {
            return Ok(ExactArrowView::new(array, exact, false)?.predicate_value(self.index));
        }
        let values = Values::new(array, primitive)?;
        let data = match values {
            Values::Fixed(values) => Operand::Text(values.value(self.index)),
            Values::Utf8View(values) => Operand::Text(values.value(self.index).as_bytes()),
            Values::BinaryView(values) => Operand::Text(values.value(self.index)),
            Values::ImportedView(values) => Self::bytes(
                validate && primitive.is_text(),
                crate::byte_views::value(values, self.index, self.views.get(array))?,
            )?,
            Values::Utf8(values) => Operand::Text(values.value(self.index).as_bytes()),
            Values::LargeUtf8(values) => Operand::Text(values.value(self.index).as_bytes()),
            Values::Binary(values) => {
                Self::bytes(validate && primitive.is_text(), values.value(self.index))?
            }
            Values::LargeBinary(values) => {
                Self::bytes(validate && primitive.is_text(), values.value(self.index))?
            }
            _ => match values.scalar(self.index) {
                ScalarValue::Float(value) if !value.is_finite() => Operand::Unavailable,
                value => Operand::Scalar(value),
            },
        };
        Ok(data)
    }

    fn bytes(validate: bool, bytes: &[u8]) -> Result<Operand<&[u8]>, CoreError> {
        if validate {
            crate::execution::text::validate_utf8(bytes)?;
        }
        Ok(Operand::Text(bytes))
    }

    fn cached(
        &self,
        slots: &mut Operands,
        scope: &Scope,
        index: usize,
    ) -> Result<Operand<()>, CoreError> {
        let slot = &mut slots.0[index];
        if let Some(value) = *slot {
            return Ok(value);
        }
        let value = self
            .operand(&scope.references()[index], true)?
            .map_text(|_| ());
        *slot = Some(value);
        Ok(value)
    }

    fn text(&self, reference: &Reference) -> Result<&[u8], CoreError> {
        match self.operand(reference, false)? {
            Operand::Text(bytes) => Ok(bytes),
            _ => Err(CoreError::Execution(
                "expected a validated Arrow predicate text operand",
            )),
        }
    }

    pub(crate) fn compare(
        &self,
        slots: &mut Operands,
        scope: &Scope,
        op: u8,
        left: usize,
        right: usize,
    ) -> Result<Truth, CoreError> {
        let a = self.cached(slots, scope, left)?;
        let b = self.cached(slots, scope, right)?;
        a.compare(b, op, |(), ()| {
            Ok(
                if self.text(&scope.references()[left])? == self.text(&scope.references()[right])? {
                    Ordering::Equal
                } else {
                    Ordering::Less
                },
            )
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::execution::text::UTF8_BYTES_CHECKED;
    use crate::scalar_conversion::TEXT_PARSE_CALLS;
    use crate::{FieldRules, FieldSpec};
    use arrow_array::{BinaryArray, Int64Array};
    use std::sync::Arc;

    #[test]
    fn repeated_comparisons_validate_and_convert_arrow_text_once_per_scope() {
        for mapped in [false, true] {
            let primitive = if mapped {
                PrimitiveType::Int64
            } else {
                PrimitiveType::Utf8
            };
            let mut schema = CompiledSchema::new(
                ["left", "right"]
                    .into_iter()
                    .map(|name| FieldSpec {
                        name: name.into(),
                        primitive,
                        nullable: true,
                        lower: None,
                        upper: None,
                        rules: FieldRules::default(),
                    })
                    .collect(),
            )
            .unwrap();
            let ids: Vec<_> = (0..128).map(|index| format!("rule_{index}")).collect();
            let plan = super::super::Plan::compile(
                &schema,
                None,
                ids.iter()
                    .map(|id| {
                        (
                            id.as_str(),
                            vec![],
                            true,
                            vec![(0, 0, vec!["left"], vec!["right"])],
                        )
                    })
                    .collect(),
            )
            .unwrap();
            schema.set_predicates(plan);
            let scope = schema.predicates().unwrap().row();
            let long = vec![b'9'; 256 * 1024];
            let left = BinaryArray::from(vec![Some(long.as_slice()), Some(b"1".as_slice())]);
            let right: ArrayRef = if mapped {
                Arc::new(Int64Array::from(vec![Some(2), Some(1)]))
            } else {
                Arc::new(BinaryArray::from(vec![None, Some(b"1".as_slice())]))
            };
            let columns: [ArrayRef; 2] = [Arc::new(left), right];
            let mapping = [mapped.then_some(PrimitiveType::Utf8), None];
            let mut slots = Operands::try_new(&schema).unwrap();
            for index in 0..2 {
                slots.reset(scope);
                let row = Row {
                    views: &Default::default(),
                    columns: &columns,
                    schema: &schema,
                    index,
                    mapped: &mapping,
                };
                let mut findings = 0;
                UTF8_BYTES_CHECKED.set(0);
                TEXT_PARSE_CALLS.set(0);
                scope
                    .evaluate(
                        |op, a, b| row.compare(&mut slots, scope, op, a, b),
                        |_, code| {
                            assert_eq!(code, crate::ErrorCode::PredicateNull);
                            findings += 1;
                            Ok(())
                        },
                    )
                    .unwrap();
                assert_eq!(findings, if index == 0 && !mapped { 128 } else { 0 });
                let expected_bytes = match (index, mapped) {
                    (0, _) => long.len(),
                    (_, true) => 1,
                    (_, false) => 2,
                };
                assert_eq!(
                    UTF8_BYTES_CHECKED.get(),
                    expected_bytes,
                    "row {index}, mapped {mapped}"
                );
                assert_eq!(
                    TEXT_PARSE_CALLS.get(),
                    usize::from(mapped),
                    "row {index}, mapped {mapped}"
                );
            }
        }
    }
}
