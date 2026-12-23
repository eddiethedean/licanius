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

interface RowValidationOptions {
  maxErrors?: number;
  memoryBudgetBytes?: number;
  maxRows?: number;
  summarize?: boolean;
}

export interface RecordValidationOptions extends RowValidationOptions {
  /** Only for stable, plain data. Direct reads may execute getters or proxy traps. */
  trusted?: boolean;
}

export interface JsonValidationOptions extends RowValidationOptions {
  maxJsonBytes?: number;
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
  readonly adapter: 'arrow' | 'records' | 'json';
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
  validateRecord(record: unknown, options?: RecordValidationOptions): ValidationReport;
  validateRecords(records: readonly unknown[], options?: RecordValidationOptions): ValidationReport;
  validateJson(input: string | Uint8Array, options?: JsonValidationOptions): ValidationReport;
}

export class LicaniusError extends Error {
  readonly code: string;
  constructor(code: string, message: string, name?: string);
}

export function loadContract(bytes: Uint8Array, options?: { limits?: ContractLimits }): CompiledContract;

export interface CompileOptions {
  name?: string;
  extra?: 'forbid' | 'ignore';
  limits?: ContractLimits;
}

declare const output: unique symbol;
declare const nullable: unique symbol;
declare const aliased: unique symbol;

export namespace lc {
  interface Nullable { readonly [nullable]: true }
  interface Aliased { readonly [aliased]: true }
  interface Schema<T> {
    readonly [output]: T;
  }

  /** Logical values under the declared names. Validation returns a report. */
  type Infer<S extends Schema<unknown>> = S[typeof output] |
    (S extends Nullable ? null : never);

  interface Field<T> extends Schema<T> {
    nullable(): this & Nullable;
    alias(name: string): this & Aliased;
  }

  interface Scalar<T> extends Field<T> {
    oneOf(values: readonly T[]): this;
  }

  interface Comparable<T> extends Scalar<T> {
    eq(value: T): this;
    ne(value: T): this;
  }

  interface Numeric<T extends number | bigint> extends Comparable<T> {
    gt(value: T): this;
    ge(value: T): this;
    lt(value: T): this;
    le(value: T): this;
    multipleOf(value: T): this;
    between(lower: T, upper: T): this;
    positive(): this;
    nonnegative(): this;
  }

  interface Lengths {
    minLength(n: number): this;
    maxLength(n: number): this;
    exactLength(n: number): this;
  }

  interface Text extends Scalar<string>, Lengths {
    minByteLength(n: number): this;
    maxByteLength(n: number): this;
    exactByteLength(n: number): this;
    startsWith(value: string): this;
    endsWith(value: string): this;
    contains(value: string): this;
    pattern(expression: string): this;
    notBlank(): this;
    email(): this;
    url(): this;
    uuid(): this;
  }

  interface Binary extends Scalar<Uint8Array>, Lengths {}
  interface List<T> extends Field<T[]>, Lengths {}

  interface ObjectSchema<T> extends Schema<T> {
    nullable(): Field<T | null>;
    alias(name: string): Field<T> & Aliased;
    compile(options?: CompileOptions): CompiledContract & Schema<T>;
    validateIpc(bytes: Uint8Array, options?: ValidationOptions): ValidationReport;
    validateTable(table: ArrowTable, options?: ValidationOptions): ValidationReport;
    validateRecord(record: unknown, options?: RecordValidationOptions): ValidationReport;
    validateRecords(records: readonly unknown[], options?: RecordValidationOptions): ValidationReport;
    validateJson(input: string | Uint8Array, options?: JsonValidationOptions): ValidationReport;
  }

  type Builder = Field<unknown> | ObjectSchema<unknown>;
  function object<F extends Record<string, Builder>>(shape: F): ObjectSchema<{
    -readonly [K in keyof F]-?: Infer<F[K]>
  }>;
  function list<S extends Builder>(item: S extends Aliased ? never : S): List<Infer<S>>;
  function int8(): Numeric<number>;
  function int16(): Numeric<number>;
  function int32(): Numeric<number>;
  function int64(): Numeric<bigint>;
  function uint8(): Numeric<number>;
  function uint16(): Numeric<number>;
  function uint32(): Numeric<number>;
  function uint64(): Numeric<bigint>;
  function float32(): Numeric<number>;
  function float64(): Numeric<number>;
  function boolean(): Comparable<boolean>;
  function string(): Text;
  function largeString(): Text;
  function binary(): Binary;
  function largeBinary(): Binary;
}
