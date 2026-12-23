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

type SmallInteger = 'int8' | 'int16' | 'int32' | 'uint8' | 'uint16' | 'uint32';
type WideInteger = 'int64' | 'uint64';
type Numeric = SmallInteger | 'float32' | 'float64';
type TextType = 'utf8' | 'largeutf8';
type BinaryType = 'binary' | 'largebinary';
type Scalar = Numeric | WideInteger | TextType | BinaryType | 'bool';
type Lengths = { minLength?: number; maxLength?: number; exactLength?: number };
type Equality<T> = { eq?: T; ne?: T; oneOf?: readonly T[] };
type Bounds<T> = Equality<T> & { gt?: T; ge?: T; lt?: T; le?: T; multipleOf?: T };

type Declaration =
  | ({ type: Numeric } & Bounds<number>)
  | ({ type: WideInteger } & Bounds<bigint>)
  | ({ type: 'bool' } & Equality<boolean>)
  | ({ type: TextType; minByteLength?: number; maxByteLength?: number; exactByteLength?: number;
       startsWith?: string; endsWith?: string; contains?: string; pattern?: string;
       notBlank?: true; oneOf?: readonly string[] } & Lengths)
  | ({ type: BinaryType; oneOf?: readonly Uint8Array[] } & Lengths)
  | ({ type: 'list'; item: Item } & Lengths)
  | { type: 'struct'; fields: ModelFields | typeof ValidationModel };

type Item = typeof ValidationModel | Scalar | (Declaration & { nullable?: boolean; alias?: never });
export type Field = Scalar | (Declaration & { nullable?: boolean; alias?: string });
export interface ModelFields { readonly [name: string]: Field }

type ValueOf<D> =
  D extends typeof ValidationModel ? ClassRow<D> :
  D extends { type: 'list'; item: infer I } ? readonly FieldValue<I>[] :
  D extends { type: 'struct'; fields: infer F } ? F extends typeof ValidationModel ? ClassRow<F> : Row<F> :
  D extends { type: infer T } ? ValueOf<T> :
  D extends WideInteger ? bigint :
  D extends Numeric ? number :
  D extends TextType ? string :
  D extends BinaryType ? Uint8Array :
  D extends 'bool' ? boolean : never;
type FieldValue<D> = ValueOf<D> | (D extends { nullable?: infer N } ? true extends N ? null : never : never);
type Row<F> = { readonly [K in keyof F]-?: FieldValue<F[K]> };

declare const modelFields: unique symbol;
export interface Model<F extends ModelFields> extends CompiledContract {
  readonly [modelFields]: F;
}

export interface ModelOptions {
  extra?: 'forbid' | 'ignore';
  limits?: ContractLimits;
}

type ModelClass<F extends ModelFields> = typeof ValidationModel & { readonly fields: F };
type ClassRow<C extends typeof ValidationModel> = C extends ModelClass<infer F> ? Row<F> : {
  readonly [K in keyof C['prototype'] as C['prototype'][K] extends Function ? never : K]: C['prototype'][K]
};
declare const decoratedRow: unique symbol;
export interface DecoratedModel<R> extends CompiledContract {
  readonly [decoratedRow]: R;
}

export abstract class ValidationModel {
  static compile<F extends ModelFields>(this: ModelClass<F>, options?: ModelOptions): Model<F>;
  static compile<C extends typeof ValidationModel>(
    this: C & (keyof C['prototype'] extends never ? never : unknown), options?: ModelOptions,
  ): DecoratedModel<ClassRow<C>>;
}

/** Logical values under the declared field names. Validation returns a report. */
export type Infer<M extends Model<ModelFields> | DecoratedModel<unknown> | typeof ValidationModel> =
  M extends Model<infer F> ? Row<F> :
  M extends DecoratedModel<infer R> ? R :
  M extends typeof ValidationModel ? ClassRow<M> : never;

type OptionsFor<T, D = Declaration> = D extends { type: infer K }
  ? T extends K ? Omit<D, 'type'> & { nullable?: boolean; alias?: string } : never : never;
// Check nullability in both directions, while accepting mutable arrays for
// readonly list types. A narrower non-null property would hide valid nulls.
type CompatibleField<Actual, Expected> =
  [Actual] extends [Expected] ? [Extract<Expected, null>] extends [Actual] ? unknown : never : never;
type FieldDecorator<Expected> = <This, Actual>(
  value: undefined,
  context: ClassFieldDecoratorContext<This, Actual> & { static: false; private: false; name: string } &
    CompatibleField<Actual, Expected>,
) => void;

/** Standard TypeScript decorator for a public instance field. */
export function field<T extends Scalar>(type: T): FieldDecorator<ValueOf<T>>;
export function field<const T extends Declaration['type'], const O extends OptionsFor<T>>(
  type: T, options: O & { type?: never } & CheckedField<O & { type: T }>,
): FieldDecorator<FieldValue<O & { type: T }>>;

// Generic inference preserves literal names but normally permits excess
// properties. Check each descriptor against its own physical type.
type RuleKeys<T, D = Declaration> = D extends { type: infer K } ? T extends K ? keyof D : never : never;
type CheckedField<D> = D extends { type: infer T }
  ? Record<Exclude<keyof D, RuleKeys<T> | 'alias' | 'nullable'>, never> &
    (D extends { fields: infer F } ? { fields: CheckedFields<F> } :
     D extends { item: infer I } ? { item: CheckedField<I> } : unknown)
  : unknown;
type CheckedFields<F> = { [K in keyof F]: CheckedField<F[K]> };

export function defineModel<const F extends ModelFields>(
  name: string, fields: F & CheckedFields<F>, options?: ModelOptions,
): Model<F>;
