//! Reopen the same borrowed, validated view before returning to JS. No
//! producer callbacks or JS handles are involved in the second pass.
use super::{
    Binding, Contract, Layouts, Options, Stream, binding,
    error::{Result, fail, limit},
};
use arrow_array::RecordBatch;
use arrow_schema::{DataType, Field, IntervalUnit, Schema};
use licanius_core::{
    exact::{ExactKind, ExactLayout, FORMAT_METADATA, IntervalKind, TimeUnit},
    text_output,
};
use std::{
    io::{self, Write},
    sync::Arc,
};

fn unit(value: TimeUnit) -> arrow_schema::TimeUnit {
    use arrow_schema::TimeUnit as Unit;
    match value {
        TimeUnit::Second => Unit::Second,
        TimeUnit::Millisecond => Unit::Millisecond,
        TimeUnit::Microsecond => Unit::Microsecond,
        TimeUnit::Nanosecond => Unit::Nanosecond,
    }
}

fn physical(field: &Field, node: &licanius_core::nested::Node, names: &[String]) -> Result<Field> {
    use DataType as D;
    use licanius_core::nested::Node;
    let node = match node {
        Node::Nullable { inner, .. } => inner.as_ref(),
        node => node,
    };
    let invalid = || {
        fail(
            "unsupported_ipc_layout",
            "unrepresentable Arrow output layout",
        )
    };
    let kind = if let Some(format) = field.metadata().get(FORMAT_METADATA) {
        let layout = ExactLayout::parse(format)
            .ok()
            .flatten()
            .ok_or_else(invalid)?;
        match layout.kind {
            ExactKind::Date32 => D::Date32,
            ExactKind::Date64 => D::Date64,
            ExactKind::Time32(u) => D::Time32(unit(u)),
            ExactKind::Time64(u) => D::Time64(unit(u)),
            ExactKind::Duration(u) => D::Duration(unit(u)),
            ExactKind::Timestamp(u) => D::Timestamp(unit(u), layout.zone.map(Arc::from)),
            ExactKind::Interval(k) => D::Interval(match k {
                IntervalKind::YearMonth => IntervalUnit::YearMonth,
                IntervalKind::DayTime => IntervalUnit::DayTime,
                IntervalKind::MonthDayNano => IntervalUnit::MonthDayNano,
            }),
            ExactKind::Decimal {
                width,
                precision,
                scale,
            } => {
                let scale = i8::try_from(scale).unwrap_or(-1);
                match width {
                    4 => D::Decimal32(precision, scale),
                    8 => D::Decimal64(precision, scale),
                    16 => D::Decimal128(precision, scale),
                    32 => D::Decimal256(precision, scale),
                    _ => return Err(invalid()),
                }
            }
        }
    } else {
        match (field.data_type(), node) {
            (
                D::Struct(fields),
                Node::Struct {
                    fields: children, ..
                },
            ) => D::Struct(
                fields
                    .iter()
                    .zip(children)
                    .map(|(f, child)| {
                        physical(f, &child.node, names)
                            .map(|f| f.with_name(&names[child.name_id as usize]))
                    })
                    .collect::<Result<Vec<_>>>()?
                    .into(),
            ),
            (D::List(child), Node::List { item, .. }) => {
                D::List(Arc::new(physical(child, item, names)?))
            }
            (kind, _) => kind.clone(),
        }
    };
    Ok(Field::new(field.name(), kind, field.is_nullable()))
}

// Arrow IPC stores signed 32-bit scales. arrow-rs's DataType uses i8.
// The writer emits a nonzero placeholder for wider scales so that the
// FlatBuffer contains a four-byte slot. Restore the declared scale only
// in our private, verified schema message. Coefficient bytes never change.
fn restore_scales(bytes: &mut [u8], contract: &Contract) -> Result<()> {
    let scales: Vec<_> = (0..contract.schema.fields().len())
        .filter_map(|i| match contract.schema.exact_rules(i)?.layout().kind {
            ExactKind::Decimal { scale, .. } => Some(scale),
            _ => None,
        })
        .collect();
    if scales.iter().all(|&scale| i8::try_from(scale).is_ok()) {
        return Ok(());
    }
    let invalid = || fail("execution", "invalid encoded decimal metadata");
    let header = bytes.get_mut(8..).ok_or_else(invalid)?;
    let message = arrow_ipc::root_as_message(header).map_err(|_| invalid())?;
    let fields = message
        .header_as_schema()
        .and_then(|s| s.fields())
        .ok_or_else(invalid)?;
    fn visit(field: arrow_ipc::Field<'_>, locations: &mut Vec<Option<usize>>) {
        if let Some(decimal) = field.type_as_decimal() {
            let table = decimal._tab;
            let offset = table.vtable().get(arrow_ipc::Decimal::VT_SCALE);
            locations.push((offset != 0).then(|| table.loc() + usize::from(offset)));
        }
        if let Some(children) = field.children() {
            for child in children {
                visit(child, locations);
            }
        }
    }
    let mut locations = Vec::with_capacity(scales.len());
    for field in fields {
        visit(field, &mut locations);
    }
    if locations.len() != scales.len() {
        return Err(invalid());
    }
    for (position, scale) in locations.into_iter().zip(scales) {
        if i8::try_from(scale).is_err() {
            let offset = position.ok_or_else(invalid)?;
            let destination = header.get_mut(offset..offset + 4).ok_or_else(invalid)?;
            if destination != (-1i32).to_le_bytes() {
                return Err(invalid());
            }
            destination.copy_from_slice(&scale.to_le_bytes());
        }
    }
    Ok(())
}

struct Sink {
    bytes: Vec<u8>,
    ceiling: usize,
}
impl Write for Sink {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        if buf.len() > self.ceiling - self.bytes.len() {
            return Err(io::Error::other("output ceiling"));
        }
        self.bytes
            .try_reserve(buf.len())
            .map_err(io::Error::other)?;
        self.bytes.extend_from_slice(buf);
        Ok(buf.len())
    }
    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

pub fn encode(
    contract: &Contract,
    options: Options,
    input: &[u8],
    layouts: &Layouts,
    ceiling: usize,
    alias: bool,
) -> Result<Vec<u8>> {
    let (_, total) = super::reservation(contract, options, layouts)?;
    let mut stream = Stream::open(input, options, total)?;
    let source = stream.source_schema();
    let mut binding = Binding::new(contract, source.fields());
    binding.map_text(layouts);
    let target = contract.nested.as_ref().map_or_else(
        || contract.schema.arrow_import_schema(),
        |tree| tree.arrow_import_schema(),
    );
    let licanius_core::nested::Node::Struct { fields: roots, .. } = contract.host.tree.as_ref()
    else {
        unreachable!("validated root")
    };
    let names = if alias {
        &contract.physical_names
    } else {
        &contract.host.names
    };
    let fields = target
        .fields()
        .iter()
        .zip(&contract.bindings.fields)
        .zip(roots)
        .map(|((f, key), root)| {
            physical(f, &root.node, names)
                .map(|f| f.with_name(if alias { &key.primary } else { &key.name }))
        })
        .collect::<Result<Vec<_>>>()?;
    let schema = Arc::new(Schema::new(fields));
    let mut sink = Sink {
        bytes: Vec::new(),
        ceiling,
    };
    let exceeded = |_| limit("maxOutputBytes", ceiling);
    let mut writer =
        arrow_ipc::writer::StreamWriter::try_new(&mut sink, &schema).map_err(exceeded)?;
    while let Some(mut raw) = stream.next_batch(total, binding.projection())? {
        let batch = binding.project(&raw)?;
        raw.views.bind(&batch)?;
        let mut columns = Vec::with_capacity(batch.num_columns());
        for (i, field) in schema.fields().iter().enumerate() {
            let array = if layouts.get(i).is_some_and(Option::is_some) {
                if batch
                    .num_rows()
                    .saturating_mul(text_output::width(&contract.schema, i))
                    > ceiling
                {
                    return Err(limit("maxOutputBytes", ceiling));
                }
                text_output::convert_column(
                    &contract.schema,
                    i,
                    batch.column(i),
                    raw.views.get(batch.column(i).as_ref()),
                )?
            } else {
                raw.column(i).clone()
            };
            columns.push(binding::byte_view(&array, field.data_type())?);
        }
        let output = RecordBatch::try_new(schema.clone(), columns)
            .map_err(|_| fail("execution", "cannot assemble Arrow output"))?;
        writer.write(&output).map_err(exceeded)?;
    }
    writer.finish().map_err(exceeded)?;
    drop(writer);
    restore_scales(&mut sink.bytes, contract)?;
    Ok(sink.bytes)
}
