use std::cmp::Ordering;

use arrow_array::{Array, ArrayRef, StructArray};

use crate::arrow_layout::Values;
use crate::exact::ExactArrowView;
use crate::{CompiledSchema, CoreError, PrimitiveType, ScalarValue};

use super::{Operand, Reference, Scope, Truth};

pub(crate) struct Row<'a> {
    pub(crate) columns: &'a [ArrayRef],
    pub(crate) schema: &'a CompiledSchema,
    pub(crate) index: usize,
    pub(crate) mapped: &'a [Option<PrimitiveType>],
}

impl Row<'_> {
    fn operand(&self, reference: &Reference) -> Result<Operand<&[u8]>, CoreError> {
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
                return self.scalar(reference.leaf, array);
            }
        }
        Err(CoreError::Execution(
            "compiled predicate has an empty operand path",
        ))
    }

    fn scalar<'a>(
        &self,
        leaf: usize,
        array: &'a dyn Array,
    ) -> Result<Operand<&'a [u8]>, CoreError> {
        let exact = self.schema.exact_rules(leaf);
        let field = self.schema.field(leaf).expect("compiled predicate leaf");
        let primitive = field.spec().primitive;
        if self.mapped.get(leaf).is_some_and(Option::is_some) {
            let text = crate::execution::text::text_at(array, self.index)?;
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
            Values::Utf8(values) => Operand::Text(values.value(self.index).as_bytes()),
            Values::LargeUtf8(values) => Operand::Text(values.value(self.index).as_bytes()),
            Values::Binary(values) => self.bytes(primitive, values.value(self.index))?,
            Values::LargeBinary(values) => self.bytes(primitive, values.value(self.index))?,
            _ => match values.scalar(self.index) {
                ScalarValue::Float(value) if !value.is_finite() => Operand::Unavailable,
                value => Operand::Scalar(value),
            },
        };
        Ok(data)
    }

    fn bytes<'a>(
        &self,
        primitive: PrimitiveType,
        bytes: &'a [u8],
    ) -> Result<Operand<&'a [u8]>, CoreError> {
        if primitive.is_text() {
            std::str::from_utf8(bytes)
                .map_err(|_| CoreError::BatchSchema("invalid UTF-8 in a present Arrow string"))?;
        }
        Ok(Operand::Text(bytes))
    }

    pub(crate) fn compare(
        &self,
        scope: &Scope,
        op: u8,
        left: usize,
        right: usize,
    ) -> Result<Truth, CoreError> {
        let left = self.operand(&scope.references()[left])?;
        let right = self.operand(&scope.references()[right])?;
        left.compare(right, op, |a, b| {
            Ok(if a == b {
                Ordering::Equal
            } else {
                Ordering::Less
            })
        })
    }
}
