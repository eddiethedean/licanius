declare const extensionName: unique symbol;
export interface ContractLimits {
  maxArtifactBytes?: number;
  maxDepth?: number;
  maxFields?: number;
  maxMetadataBytes?: number;
  maxWorkspaceBytes?: number;
}

export interface ValidationOptions {
  workers?: number;
  coerce?: boolean;
  textSources?: Readonly<Record<string, 'Utf8' | 'LargeUtf8' | 'Utf8View'>>;
  maxErrors?: number;
  memoryBudgetBytes?: number;
  maxIpcBytes?: number;
  maxBatches?: number;
  maxLogicalVisits?: number;
  summarize?: boolean;
}

export interface RowValidationOptions {
  coerce?: boolean;
  maxErrors?: number;
  memoryBudgetBytes?: number;
  maxRows?: number;
  summarize?: boolean;
}

interface CsvLexicalOptions {
  comment?: string;
  skipRows?: number;
  skipRowsAfterHeader?: number;
  maxPreambleBytes?: number;
  trim?: 'none' | 'left' | 'right' | 'both';
  delimiter?: string;
  quoteChar?: string | null;
  escapeChar?: string | null;
  doubleQuote?: boolean;
  skipInitialSpace?: boolean;
  allowBareCR?: boolean;
  allowUtf8Bom?: boolean;
  skipBlankLines?: boolean;
  maxFieldBytes?: number;
  maxRecordBytes?: number;
  maxFields?: number;
  chunkBytes?: number;
  signal?: AbortSignal;
}
export type CsvColumnFormat =
  | { trueValues: readonly string[]; falseValues: readonly string[] }
  | { decimalPoint?: '.' | ','; thousands?: '.' | ',' | "'" | ' ' | '_' }
  | { pattern: string };
export interface CsvOptions extends RowValidationOptions, CsvLexicalOptions {
  header?: true | readonly string[];
  headerTrim?: boolean;
  headerMap?: Readonly<Record<string, string>>;
  nullTokens?: readonly string[];
  columnNullTokens?: Readonly<Record<string, readonly string[]>>;
  columnFormats?: Readonly<Record<string, CsvColumnFormat>>;
}
export interface CsvStringOptions extends CsvLexicalOptions {
  header?: boolean;
  memoryBudgetBytes?: number;
  maxRows?: number;
}
export interface CsvProgress {
  readonly bytesProcessed: bigint;
  readonly rowsExamined: bigint;
  readonly rowsAccepted: bigint;
  readonly rowsRejected: bigint;
  readonly commentsSkipped: bigint;
  readonly rowsSkippedAfterHeader: bigint;
  readonly blankRowsSkipped: bigint;
}
export interface CsvLocation {
  readonly rowIndex: bigint;
  readonly start: bigint;
  readonly end: bigint;
}
export interface CsvAccepted<T> extends CsvLocation {
  readonly kind: 'accepted';
  readonly row: T;
  readonly rawBytes?: Uint8Array;
}
export interface CsvRejected extends CsvLocation {
  readonly kind: 'rejected';
  readonly errorCount: bigint;
  readonly errors: readonly ValidationIssue[];
  readonly truncated: boolean;
  readonly rawBytes?: Uint8Array;
}
export type CsvEvent<T> = CsvAccepted<T> | CsvRejected;
export interface CsvStringRows extends AsyncIterableIterator<string[]> {
  readonly progress: CsvProgress;
  readonly header: string[] | null;
  readonly location: CsvLocation | null;
  return(): Promise<IteratorResult<string[]>>;
}
export interface CsvRejectionOptions extends CsvOptions {
  includeRaw?: boolean;
  maxRowErrors?: number;
}
export interface CsvBatchOptions extends CsvRowOptions {
  batchRows: number;
  maxBatchOutputBytes?: number;
}
export type CsvSource = { path: string } | AsyncIterable<Uint8Array>;
export interface CsvRowOptions extends CsvOptions {
  names?: 'declared' | 'alias';
  maxRowOutputBytes?: number;
}
interface CsvTotals {
  readonly progress: CsvProgress;
  readonly rowsAccepted: bigint | null;
  readonly rowsRejected: bigint | null;
  readonly commentsSkipped: bigint | null;
  readonly rowsSkippedAfterHeader: bigint | null;
  readonly report: ValidationReport | null;
  readonly rowsSkipped: bigint | null;
  readonly blankRowsSkipped: bigint | null;
}
export interface ValidCsvRows<T> extends AsyncIterableIterator<T>, CsvTotals {
  return(): Promise<IteratorResult<T>>;
}
export interface ValidCsv extends AsyncIterable<Uint8Array>, CsvTotals {
  readonly destroyed: boolean;
  read(size?: number): Uint8Array | null;
  pause(): this;
  resume(): this;
  destroy(error?: Error): this;
  on(event: string, listener: (...args: any[]) => void): this;
  once(event: string, listener: (...args: any[]) => void): this;
  pipe<T>(destination: T, options?: { end?: boolean }): T;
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
  readonly adapter: 'arrow' | 'records' | 'columns' | 'csv' | 'json';
  readonly operation: 'validate' | 'normalize' | 'check_schema';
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
  readonly effectiveWorkers: number;
  readonly execution: { readonly requestedWorkers: number; readonly effectiveWorkers: number; readonly simdBackends: readonly string[] };
  raiseForErrors(): void;
  readonly encodedIpcBytes: number;
  readonly copiedIpcBytes: number;
  readonly borrowedBufferBytes?: number;
  readonly copiedBufferBytes?: number;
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

export type ArrowMetadata = readonly (readonly [Uint8Array, Uint8Array])[];
export interface BufferField {
  readonly format: string;
  readonly name?: string;
  readonly nullable?: boolean;
  readonly metadata?: ArrowMetadata;
  readonly dictionary?: BufferField;
  readonly children?: readonly BufferField[];
  readonly keysSorted?: boolean;
}
export interface BufferSchema { readonly fields: readonly BufferField[]; readonly metadata?: ArrowMetadata }
export interface BufferColumn {
  readonly length: number;
  readonly offset?: number;
  readonly validity?: Uint8Array;
  readonly validityOffset?: number;
  readonly buffers?: readonly Exclude<ArrayBufferView, DataView>[];
  readonly children?: readonly BufferColumn[];
  readonly dictionary?: BufferColumn;
}
export interface BufferInput {
  readonly schema: BufferSchema;
  readonly batches: readonly { readonly length: number; readonly columns: readonly BufferColumn[] }[];
}
export type Route = 'record' | 'records' | 'columns' | 'csv' | 'json' | 'ipc' | 'table' | 'buffers';
type RouteOptions<R extends Route> =
  R extends 'record' | 'records' ? RecordValidationOptions :
  R extends 'csv' ? CsvOptions :
  R extends 'columns' ? RowValidationOptions :
  R extends 'json' ? JsonValidationOptions : ValidationOptions;
type InspectionKeys = keyof (CsvOptions & RecordValidationOptions & JsonValidationOptions & ValidationOptions);
// Keep keyof outside the route conditional so union routes share only common options.
type OptionsForRoute<R extends Route> = RouteOptions<R> &
  { [K in Exclude<InspectionKeys, keyof RouteOptions<R>>]?: never } & (
  | ([R] extends ['csv'] ? { operation: 'filter_rows'; includeSourcePosition?: boolean; names?: 'declared' | 'alias'; maxRowOutputBytes?: number; maxOutputBytes?: never } : never)
  | ([R] extends ['csv'] ? { operation: 'filter' | 'invalid_csv'; names?: never; maxOutputBytes?: never } : never)
  | ([R] extends ['csv'] ? { operation: 'events' } & CsvRowOptions & CsvRejectionOptions : never)
  | ([R] extends ['csv'] ? { operation: 'invalid_rows' } & CsvRejectionOptions : never)
  | ([R] extends ['csv'] ? { operation: 'batches' } & Partial<CsvBatchOptions> : never)
  | { operation?: 'validate' | 'check_schema'; names?: never; maxOutputBytes?: never }
  | { operation: 'normalize'; trusted?: never; names?: 'declared' | 'alias'; maxOutputBytes?: number }
);
// The standalone 0.17 type describes options for any one route.
export type InspectionOptions<R extends Route | undefined = undefined> =
  [R] extends [Route] ? OptionsForRoute<R> : { [K in Route]: OptionsForRoute<K> }[Route];
export type Support = { readonly supported: false; readonly reason: UnsupportedReason }
  | { readonly supported: true; readonly reason: null };
export type Estimate = Extract<Support, { supported: false }> | {
  readonly supported: true; readonly estimate: 'exact' | 'unknown'; readonly requiredBytes: number | null;
  readonly categories: readonly { readonly name: string; readonly bytes: number }[];
};
export interface NormalizeOptions extends RowValidationOptions {
  names?: 'declared' | 'alias';
  maxOutputBytes?: number;
}
type NormalizedReport<V extends boolean> = Omit<Extract<ValidationReport, { valid: V }>, 'operation'> &
  { readonly operation: 'normalize' };
export type Normalized<T> =
  | { readonly report: NormalizedReport<true>; readonly output: T }
  | { readonly report: NormalizedReport<false>; readonly output: null };
type Columns<T> = { [K in keyof T]: T[K][] };
export interface RecordReader<T, A> {
  open(): this;
  close(): void;
  checkSupport(options?: RowValidationOptions): Support;
  estimateWorkspace(options?: RowValidationOptions): Estimate;
  validate(options?: RowValidationOptions): ValidationReport;
  normalize(options: NormalizeOptions & { names: 'alias' }): Normalized<A[]>;
  normalize(options?: NormalizeOptions & { names?: 'declared' }): Normalized<T[]>;
  normalize(options?: NormalizeOptions): Normalized<T[] | A[]>;
}
interface Operations<T,A> {
  validateCsv(input: Uint8Array, options?: CsvOptions): ValidationReport;
  validateCsv(input: CsvSource, options?: CsvOptions): Promise<ValidationReport>;
  normalizeCsv(input: Uint8Array, options: CsvOptions & NormalizeOptions & { names: 'alias' }): Normalized<A[]>;
  normalizeCsv(input: Uint8Array, options?: CsvOptions & NormalizeOptions & { names?: 'declared' }): Normalized<T[]>;
  normalizeCsv(input: Uint8Array, options?: CsvOptions & NormalizeOptions): Normalized<T[] | A[]>;
  normalizeCsv(input: CsvSource, options: CsvOptions & NormalizeOptions & { names: 'alias' }): Promise<Normalized<A[]>>;
  normalizeCsv(input: CsvSource, options?: CsvOptions & NormalizeOptions & { names?: 'declared' }): Promise<Normalized<T[]>>;
  normalizeCsv(input: CsvSource, options?: CsvOptions & NormalizeOptions): Promise<Normalized<T[] | A[]>>;
  openInvalidCsv(input: Uint8Array | CsvSource, options?: CsvOptions): ValidCsv;
  openInvalidCsvRows(input: Uint8Array | CsvSource, options?: CsvRejectionOptions): ValidCsvRows<CsvRejected>;
  openCsvEvents(input: Uint8Array | CsvSource, options: CsvRowOptions & CsvRejectionOptions & { names: 'alias' }): ValidCsvRows<CsvEvent<A>>;
  openCsvEvents(input: Uint8Array | CsvSource, options?: CsvRowOptions & CsvRejectionOptions & { names?: 'declared' }): ValidCsvRows<CsvEvent<T>>;
  openCsvEvents(input: Uint8Array | CsvSource, options?: CsvRowOptions & CsvRejectionOptions): ValidCsvRows<CsvEvent<T | A>>;
  openValidCsvBatches(input: Uint8Array | CsvSource, options: CsvBatchOptions & { names: 'alias' }): ValidCsvRows<A[]>;
  openValidCsvBatches(input: Uint8Array | CsvSource, options: CsvBatchOptions & { names?: 'declared' }): ValidCsvRows<T[]>;
  openValidCsvBatches(input: Uint8Array | CsvSource, options: CsvBatchOptions): ValidCsvRows<(T | A)[]>;
  openValidCsvRows(input: Uint8Array | CsvSource, options: CsvRowOptions & { includeSourcePosition: true; names: 'alias' }): ValidCsvRows<CsvAccepted<A>>;
  openValidCsvRows(input: Uint8Array | CsvSource, options: CsvRowOptions & { includeSourcePosition: true; names?: 'declared' }): ValidCsvRows<CsvAccepted<T>>;
  openValidCsvRows(input: Uint8Array | CsvSource, options: CsvRowOptions & { includeSourcePosition: true }): ValidCsvRows<CsvAccepted<T | A>>;
  openValidCsvRows(input: Uint8Array | CsvSource, options: CsvRowOptions & { includeSourcePosition?: false; names: 'alias' }): ValidCsvRows<A>;
  openValidCsvRows(input: Uint8Array | CsvSource, options?: CsvRowOptions & { includeSourcePosition?: false; names?: 'declared' }): ValidCsvRows<T>;
  openValidCsvRows(input: Uint8Array | CsvSource, options?: CsvRowOptions & { includeSourcePosition?: false }): ValidCsvRows<T | A>;
  openValidCsv(input: Uint8Array | CsvSource, options?: CsvOptions): ValidCsv;
  readRecords<S extends Iterable<unknown>>(source: S | (() => S), config?: {
    reusable?: boolean; reopenable?: boolean; release?: (source: S) => void;
  }): RecordReader<T,A>;
  exportContract(): Uint8Array;
  inspect(): { model_name: string; family: string; root: { fields: { name: string; type: { kind: string } }[] } };
  outputKeys(path?: readonly string[], names?: 'declared' | 'alias'): readonly string[];
  checkSupport<R extends Route>(route: R, options?: InspectionOptions<R>): Support;
  estimateWorkspace<R extends Route>(route: R, options?: InspectionOptions<R>): Estimate;
  normalizeIpc(bytes: Uint8Array, options?: ValidationOptions & Pick<NormalizeOptions, 'names' | 'maxOutputBytes'>): Normalized<Uint8Array>;
  normalizeTable(table: ArrowTable, options?: ValidationOptions & Pick<NormalizeOptions, 'names' | 'maxOutputBytes'>): Normalized<ArrowTable>;
  validateBuffers(input: BufferInput, options?: ValidationOptions): ValidationReport;
  checkSchemaBuffers(schema: BufferSchema, options?: ValidationOptions): Omit<ValidationReport,'stage' | 'operation'> & { readonly operation: 'check_schema'; readonly stage: 'metadata' | null };
  checkSchemaIpc(bytes: Uint8Array, options?: ValidationOptions): Omit<ValidationReport,'stage' | 'operation'> & { readonly operation: 'check_schema'; readonly stage: 'metadata' | null };
  validateColumns(input: unknown, options?: RowValidationOptions): ValidationReport;
  normalizeRecord(input: unknown, options: NormalizeOptions & { names: 'alias' }): Normalized<A>;
  normalizeRecord(input: unknown, options?: NormalizeOptions & { names?: 'declared' }): Normalized<T>;
  normalizeRecord(input: unknown, options?: NormalizeOptions): Normalized<T | A>;
  normalizeRecords(input: readonly unknown[], options: NormalizeOptions & { names: 'alias' }): Normalized<A[]>;
  normalizeRecords(input: readonly unknown[], options?: NormalizeOptions & { names?: 'declared' }): Normalized<T[]>;
  normalizeRecords(input: readonly unknown[], options?: NormalizeOptions): Normalized<T[] | A[]>;
  normalizeJson(input: string | Uint8Array, options: NormalizeOptions & JsonValidationOptions & { names: 'alias' }): Normalized<A[]>;
  normalizeJson(input: string | Uint8Array, options?: NormalizeOptions & { names?: 'declared' } & JsonValidationOptions): Normalized<T[]>;
  normalizeJson(input: string | Uint8Array, options?: NormalizeOptions & JsonValidationOptions): Normalized<T[] | A[]>;
  normalizeColumns(input: unknown, options: NormalizeOptions & { names: 'alias' }): Normalized<Columns<A>>;
  normalizeColumns(input: unknown, options?: NormalizeOptions & { names?: 'declared' }): Normalized<Columns<T>>;
  normalizeColumns(input: unknown, options?: NormalizeOptions): Normalized<Columns<T> | Columns<A>>;
  validateIpc(bytes: Uint8Array, options?: ValidationOptions): ValidationReport;
  validateTable(table: ArrowTable, options?: ValidationOptions): ValidationReport;
  validateRecord(record: unknown, options?: RecordValidationOptions): ValidationReport;
  validateRecords(records: readonly unknown[], options?: RecordValidationOptions): ValidationReport;
  validateJson(input: string | Uint8Array, options?: JsonValidationOptions): ValidationReport;
}

export interface CompiledContract<T = unknown, A = unknown> extends Operations<T,A> {
  readonly modelName: string;
}

export class LicaniusError extends Error {
  readonly byteOffset?: number;
  readonly limitName?: string;
  readonly code: string;
  constructor(code: string, message: string, name?: string);
}

export function loadContract(bytes: Uint8Array, options?: { limits?: ContractLimits }): CompiledContract;

export interface CompileOptions {
  family?: 'base' | 'records' | 'columns' | 'json' | 'arrow';
  predicates?: readonly object[];
  datasetRules?: readonly object[];
  name?: string;
  extra?: 'forbid' | 'ignore';
  limits?: ContractLimits;
}

declare const aliasOutput: unique symbol;
declare const output: unique symbol;
declare const nullable: unique symbol;
declare const formatted: unique symbol;
declare const excluded: unique symbol;
declare const uniqueKey: unique symbol;
declare const aliased: unique symbol;

export namespace lc {
  namespace csv {
    const CSV: Readonly<{delimiter: ','}>;
    const TSV: Readonly<{delimiter: '\t'}>;
    function openRows(source: Uint8Array | CsvSource, options?: CsvStringOptions): CsvStringRows;
    function preview(source: Uint8Array | CsvSource, options: CsvStringOptions & {rows: number; maxOutputBytes?: number}):
      Promise<{header: string[] | null; rows: string[][]; locations: CsvLocation[]; eof: boolean}>;
    function sniff(sample: Uint8Array): Readonly<{inconclusive: boolean; records: number; candidates: readonly string[];
      delimiter: string | null; quoteChar: string | null; escapeChar: string | null}>;
  }
  interface Nullable { readonly [nullable]: true }
  interface Aliased<K extends string = string> { readonly [aliased]: K }
  interface Formatted { readonly [formatted]: true }
  interface Excluded { readonly [excluded]: true }
  interface AliasOptions { accept?: readonly string[]; allowName?: boolean }
  interface Schema<T,A = T> {
    readonly [aliasOutput]: A;
    readonly [output]: T;
  }

  /** Logical values under the declared names. Validation returns a report. */
  type Infer<S extends Schema<unknown>> = S[typeof output] |
    (S extends Nullable ? null : never);

  type ArrowExtension<Name extends string> = { readonly [extensionName]: Name };
  interface Bool8 extends Field<boolean> { eq(value: boolean): this }
  interface TensorOptions {
    readonly dimNames?: readonly string[];
    readonly permutation?: readonly number[];
  }
  function bool8(): Bool8;
  function arrowJson(storage: Text): Field<string>;
  function arrowUuid(): Field<ArrowExtension<'arrow.uuid'>>;
  function opaque<S extends Builder>(storage: Item<S>, options: {
    readonly vendorName: string; readonly typeName: string;
  }): Field<ArrowExtension<'arrow.opaque'>>;
  function fixedShapeTensor<S extends Builder>(item: Item<S>, options: TensorOptions & {
    readonly shape: readonly number[];
  }): Field<ArrowExtension<'arrow.fixed_shape_tensor'>>;
  function variableShapeTensor<S extends Builder>(item: Item<S>, options: TensorOptions & {
    readonly rank: number; readonly uniformShape?: readonly (number | null)[];
  }): Field<ArrowExtension<'arrow.variable_shape_tensor'>>;
  function timestampWithOffset(unit: Unit, options?: { readonly offsetStorage?: Layer }): Field<ArrowExtension<'arrow.timestamp_with_offset'>>;
  type RunWidth = 'int16' | 'int32' | 'int64';
  type IndexWidth = RunWidth | 'int8' | 'uint8' | 'uint16' | 'uint32' | 'uint64';
  type Layer = readonly ['dictionary', IndexWidth] | readonly ['run_end', RunWidth];
  interface Field<T,A = T> extends Schema<T,A> {
    dictionary(width: IndexWidth): this;
    runEnd(width: RunWidth): this;
    encodingChain(layers: readonly [Layer, Layer, ...Layer[]]): this;
    nullable(): this & Nullable;
    alias<K extends string>(name: K, options?: AliasOptions): this & Aliased<K>;
    exclude(ifPresent?: 'ignore' | 'forbid' | null): this & Excluded;
  }

  interface JsonField<T,A = T> extends Field<T,A> {
    jsonFormat(): this & Formatted;
  }

  interface Scalar<T> extends Field<T> {
    oneOf(values: readonly T[]): this;
  }

  interface Comparable<T> extends Scalar<T> {
    eq(value: T): this;
    ne(value: T): this;
  }

  interface Numeric<T extends number | bigint> extends OrderedNumeric<T> {}
  interface OrderedNumeric<T extends number | bigint> extends Comparable<T> {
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
    fullMatch(expression: string): this;
    pattern(expression: string): this;
    notBlank(): this;
    email(): this;
    url(): this;
    uuid(): this;
  }

  interface Binary extends Scalar<Uint8Array>, Lengths {}
  interface List<T,A = T> extends Field<T[],A[]>, Lengths {}
  interface JsonList<T,A = T> extends List<T,A> { jsonFormat(): this & Formatted }

  interface ObjectSchema<T, A = T> extends Schema<T,A>, Operations<T,A> {
    nullable(): JsonField<T | null,A | null>;
    alias<K extends string>(name: K, options?: AliasOptions): JsonField<T,A> & Aliased<K>;
    exclude(ifPresent?: 'ignore' | 'forbid' | null): JsonField<T,A> & Excluded;
    jsonFormat(): JsonField<T,A> & Formatted;
    compile(options?: CompileOptions): CompiledContract<T,A> & Schema<T,A>;
  }

  type AliasValue<S extends Schema<unknown>> = S[typeof aliasOutput] | (S extends Nullable ? null : never);
  type Builder = Field<unknown> | ObjectSchema<unknown,unknown>;
  type Shape<F extends Record<string, Builder>, Alias extends boolean> = {
    -readonly [K in keyof F as F[K] extends Excluded ? never :
      Alias extends true ? F[K] extends Aliased<infer N> ? N : K : K]-?: Alias extends true ? AliasValue<F[K]> : Infer<F[K]>
  };
  type Model<F extends Record<string, Builder>> = ObjectSchema<Shape<F,false>, Shape<F,true>>;
  function object<F extends Record<string, Builder>>(shape: F): Model<F>;
  function objectEntries<const E extends readonly (readonly [string, Builder])[]>(entries: E):
    Model<{ [P in E[number] as P[0]]: P[1] }>;
  type Unit = 's' | 'ms' | 'us' | 'ns';
  type DateValue = { readonly days: bigint };
  type TimestampValue = { readonly ticks: bigint; readonly unit: Unit; readonly timezone: string | null };
  type DecimalValue = { readonly coefficient: bigint; readonly scale: number };
  interface Exact<T> extends Field<T> {
    eq(value: bigint): this;
    ne(value: bigint): this;
    gt(value: bigint): this;
    ge(value: bigint): this;
    lt(value: bigint): this;
    le(value: bigint): this;
    multipleOf(value: bigint): this;
    between(lower: bigint, upper: bigint): this;
    positive(): this;
    nonnegative(): this;
    oneOf(values: readonly bigint[]): this;
  }
  interface Interval<T> extends Comparable<T> {
    component(name: 'months' | 'days' | 'milliseconds' | 'nanoseconds', constraint: Numeric<number> | Numeric<bigint>): this;
  }
  function date32(): Exact<DateValue>;
  function date64(): Exact<bigint>;
  function timestamp(unit: Unit, timezone: string | null): Exact<TimestampValue>;
  function time32(unit: 's' | 'ms'): Exact<bigint>;
  function time64(unit: 'us' | 'ns'): Exact<bigint>;
  function duration(unit: Unit): Exact<bigint>;
  function decimal(precision: number, scale: number): Exact<DecimalValue>;
  const decimal32: typeof decimal, decimal64: typeof decimal, decimal128: typeof decimal, decimal256: typeof decimal;
  function yearMonthInterval(): Interval<readonly [bigint]>;
  function dayTimeInterval(): Interval<readonly [bigint,bigint]>;
  function monthDayNanoInterval(): Interval<readonly [bigint,bigint,bigint]>;
  type FieldOptions = Aliased | Excluded | Formatted;
  type Item<S extends Builder> = S extends FieldOptions ? never : S;
  function list<S extends Builder>(item: Item<S>): JsonList<Infer<S>,AliasValue<S>>;
  function largeList<S extends Builder>(item: Item<S>): List<Infer<S>,AliasValue<S>>;
  const listView: typeof largeList, largeListView: typeof largeList;
  function fixedSizeList<S extends Builder>(item: Item<S>, width: number): List<Infer<S>,AliasValue<S>>;
  interface UniqueKey { readonly [uniqueKey]: true }
  interface MapOptions { keysSorted?: boolean; uniqueKeys?: boolean }
  function map<K extends Builder,V extends Builder>(
    key: [Infer<K>] extends [never] ? never : null extends Infer<K> ? never : Item<K>,
    value: Item<V>, options?: [K] extends [UniqueKey] ? MapOptions : MapOptions & { uniqueKeys?: false }
  ): List<[Infer<K>, Infer<V>], [AliasValue<K>, AliasValue<V>]>;
  type Variant = readonly [number, string, Builder];
  type VariantValue<T, Alias extends boolean> = T extends readonly [infer I, infer N, infer S extends Builder]
    ? { typeId: I; name: N; value: Alias extends true ? AliasValue<S> : Infer<S> } : never;
  type CheckedVariants<T extends readonly Variant[]> = {
    [P in keyof T]: T[P][2] extends Nullable | FieldOptions ? never :
      null extends Infer<T[P][2]> ? never : T[P]
  };
  function denseUnion<const T extends readonly [Variant, ...Variant[]]>(
    variants: T & CheckedVariants<T>
  ): Field<VariantValue<T[number],false>,VariantValue<T[number],true>>;
  const sparseUnion: typeof denseUnion;
  function int8(): Numeric<number> & UniqueKey;
  function int16(): Numeric<number> & UniqueKey;
  function int32(): Numeric<number> & UniqueKey;
  function int64(): Numeric<bigint> & UniqueKey;
  function uint8(): Numeric<number> & UniqueKey;
  function uint16(): Numeric<number> & UniqueKey;
  function uint32(): Numeric<number> & UniqueKey;
  function uint64(): Numeric<bigint> & UniqueKey;
  function nullType(): Field<never>;
  function float16(): OrderedNumeric<number>;
  function fixedSizeBinary(width: number): Binary;
  function binaryView(): Binary;
  function stringView(): Text;
  function float32(): Numeric<number>;
  function float64(): Numeric<number>;
  interface BooleanField extends Comparable<boolean> {}
  function boolean(): BooleanField;
  function string(): Text & UniqueKey;
  function largeString(): Text & UniqueKey;
  function binary(): Binary & UniqueKey;
  function largeBinary(): Binary & UniqueKey;
}
