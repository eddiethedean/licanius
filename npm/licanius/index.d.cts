export interface ContractLimits {
  maxArtifactBytes?: number;
  maxDepth?: number;
  maxFields?: number;
  maxMetadataBytes?: number;
  maxWorkspaceBytes?: number;
}

export interface ValidationOptions {
  maxErrors?: number;
  memoryBudgetBytes?: number;
  maxIpcBytes?: number;
  maxBatches?: number;
  summarize?: boolean;
}

export type DiagnosticPath = readonly (string | number)[];

export interface ValidationIssue {
  readonly row: bigint | null;
  readonly fieldIndex: number | null;
  readonly field: string | null;
  readonly code: string;
  readonly scope: 'schema' | 'field' | 'row' | 'item' | 'dataset';
  readonly path: DiagnosticPath;
  readonly pathTruncated: boolean;
  readonly component: string | null;
  readonly ruleId: string | null;
  readonly sourceIndex: number | null;
  readonly sourceName: string | null;
  readonly expectedType: string | null;
  readonly actualType: string | null;
}

export interface FailureCount {
  readonly fieldIndex: number | null;
  readonly field: string | null;
  readonly code: string;
  readonly count: bigint;
}

export interface UnsupportedReason {
  readonly adapter: 'arrow';
  readonly operation: 'validate';
  readonly feature: string;
  readonly path: DiagnosticPath;
  readonly pathTruncated: boolean;
}

interface ReportFields {
  readonly operation: 'validate';
  readonly rowsExamined: bigint;
  readonly errors: readonly ValidationIssue[];
  readonly failureSummary: readonly FailureCount[] | null;
  readonly truncated: boolean;
  readonly managedBytes: number;
  readonly effectiveWorkers: 0 | 1;
  readonly encodedIpcBytes: number;
  readonly copiedIpcBytes: number;
  readonly alignmentCopyUpperBoundBytes: number;
  readonly decoderPeakUpperBoundBytes: number;
}

export type ValidationReport = ReportFields & (
  | { readonly status: 'valid'; readonly valid: true; readonly stage: 'data'; readonly errorCount: 0n; readonly unsupported: null }
  | { readonly status: 'invalid'; readonly valid: false; readonly stage: 'metadata' | 'data'; readonly errorCount: bigint; readonly unsupported: null }
  | { readonly status: 'unsupported'; readonly valid: false; readonly stage: null; readonly errorCount: null; readonly unsupported: UnsupportedReason }
);

/** Structural shape of the optional Apache Arrow JS peer's Table. */
export interface ArrowTable {
  readonly schema: object;
  readonly batches: readonly object[];
}

export interface CompiledContract {
  readonly modelName: string;
  validateIpc(bytes: Uint8Array, options?: ValidationOptions): ValidationReport;
  validateTable(table: ArrowTable, options?: ValidationOptions): ValidationReport;
}

export class LicaniusError extends Error {
  readonly code: string;
  constructor(code: string, message: string, name?: string);
}

export function loadContract(bytes: Uint8Array, options?: { limits?: ContractLimits }): CompiledContract;
