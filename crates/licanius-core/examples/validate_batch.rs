use std::{error::Error, sync::Arc};

use arrow_array::{RecordBatch, UInt64Array};
use arrow_schema::{DataType, Field, Schema};
use licanius_core::{
    ArrowExecution, Bound, BoundValue, CompiledSchema, ErrorCode, FieldRules, FieldSpec,
    PrimitiveType, WorkspacePlan,
};

fn main() -> Result<(), Box<dyn Error>> {
    let schema = CompiledSchema::new(vec![FieldSpec {
        name: "value".into(),
        primitive: PrimitiveType::UInt64,
        nullable: false,
        lower: Some(Bound {
            value: BoundValue::Integer(1),
            inclusive: true,
        }),
        upper: None,
        rules: FieldRules::default(),
    }])?;

    let arrow_schema = Arc::new(Schema::new(vec![Field::new(
        "value",
        DataType::UInt64,
        false,
    )]));
    let batch = RecordBatch::try_new(arrow_schema, vec![Arc::new(UInt64Array::from(vec![2, 0]))])?;

    let max_errors = 1;
    let workers = 1;
    let summarize = true;
    let budget =
        WorkspacePlan::for_arrow_schema(&schema, max_errors, workers, summarize)?.required_bytes;
    let (mut validation, _schema_issues) =
        ArrowExecution::try_new(&schema, max_errors, workers, summarize, budget)?;
    validation.add_batch(&batch)?;
    let report = validation.finish()?;

    assert_eq!(report.rows_examined, 2);
    assert_eq!(report.error_count, 1);
    let issue = &report.samples[0];
    assert_eq!(issue.row, 1);
    assert_eq!(issue.code, ErrorCode::LowerBound);
    println!(
        "{} rows, {} issue: row {} {}",
        report.rows_examined,
        report.error_count,
        issue.row,
        issue.code.as_str()
    );
    Ok(())
}
