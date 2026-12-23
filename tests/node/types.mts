import { loadContract, type ValidationIssue, type ValidationReport } from 'licanius';
import { makeTable } from 'apache-arrow';

const plan = loadContract(new Uint8Array(), { limits: { maxDepth: 64 } });
plan.validateIpc(new Uint8Array(), { maxErrors: undefined });
const report: ValidationReport = plan.validateTable(makeTable({ id: Uint32Array.of(1) }));
if (report.status === 'invalid') {
  const count: bigint = report.errorCount;
  const first: ValidationIssue | undefined = report.errors[0];
  void [count, first];
}
// @ts-expect-error report counts are exact
const invalid: number = report.rowsExamined;
void invalid;
