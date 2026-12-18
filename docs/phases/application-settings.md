---
tags:
  - Planned work
search:
  boost: 0.25
---

# Future phase — application settings

**Unscheduled proposal.** Part of the [reader API follow-ups](../../ROADMAP.md#reader-api-follow-ups). Version, implementation and release approval are pending.

**Goal.** Extend the [reader settings foundation](../READERS.md#reader-settings) to general application configuration. Applications can construct and reuse validated configuration without a reader, a validation model or any optional adapter. Reader settings inherit the same behavior and add only their format's options. Both use [automatic dataclasses](../READERS.md#automatic-dataclasses-for-settings).

```python
from dataclasses import field, replace
from typing import Annotated
import licanius as lc

class RetrySettings(lc.BaseSettings):
    attempts: Annotated[int, lc.Ge(1)] = 3
    delay_seconds: Annotated[float, lc.Ge(0.0)] = 0.5

class AppSettings(lc.BaseSettings):
    service: Annotated[str, lc.NotBlank()]
    workers: Annotated[int, lc.Gt(0)] = 4
    retry: RetrySettings = field(default_factory=RetrySettings)

    @lc.settings_check
    def check_retry_delay(self) -> None:
        if self.workers > 1 and self.retry.attempts > 1 and self.retry.delay_seconds == 0:
            raise ValueError("Concurrent retries require a delay")

config = AppSettings(service="billing")
batch = replace(config, workers=8)
assert config.workers == 4 and batch.workers == 8
assert config.retry is batch.retry
```

The retry policy in this example belongs to the application. Licanius supplies the [constructor checks](../READERS.md#validating-custom-settings), [runtime types](#runtime-types-for-settings) and [scalar constraints](../READERS.md#settings-constraint-support). Use the generated keyword-only constructor and standard dataclass utilities. A nested settings field accepts an already validated instance of the declared class or a compatible subclass. A raw dict fails the field check. Replacing a parent reruns its checks and preserves unchanged nested instances.

| Choose | When |
|---|---|
| `lc.BaseSettings` | The application owns the values and wants a validated object at construction. |
| `records.RecordsSettings`, `arrow.ArrowSettings`, `json.JsonSettings` | A reader needs its format's options. Compose shared application settings as fields. |
| `lc.ValidationModel` | A reader checks external data and returns a report or normalized output. |

Keep `BaseSettings` free of reader limits and execution methods. Plain application settings cannot substitute for a reader's required settings type. An application may still use its own values to construct a reader or pass method options. Constructors take typed values. The [dictionary construction proposal](#constructing-settings-from-a-dictionary) covers in-memory input. File and environment loading, source precedence and serialization remain outside this proposal. Standard dataclass representations and custom exception text remain the author's responsibility.

**Package boundary.** Keep one Python identity for the base class and decorator across the facade and all adapters. For standalone constrained settings, use the [shared scalar helper](../READERS.md#sharing-scalar-checks-with-the-engine) from the first installed adapter in the order records, JSON, Arrow. The base installation always includes records. Call it directly without constructing a records reader. Adapter settings continue to use their own wheel's helper. Choose the provider by settings family, independently of import order. Unconstrained settings require no native plan. A separate settings distribution is unnecessary for this design.

## Runtime types for settings

**Agreed direction.** Check supported Python annotations even when there is no Licanius metadata. Validate the shape once at construction, before scalar constraints and custom checks. The reader's `coerce` flag applies only to source data.

```python
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import licanius_records as records

@dataclass(frozen=True, slots=True)
class RetryPolicy:
    attempts: int

class ClientSettings(records.RecordsSettings):
    hosts: Sequence[str]
    ports: Mapping[str, int]
    retry: RetryPolicy | None = None
    timeout: Annotated[float | None, lc.Gt(0.0)] = None

hosts = ["primary", "replica"]
config = ClientSettings(hosts=hosts, ports={"primary": 5432}, retry=RetryPolicy(3))
hosts.clear()
assert tuple(config.hosts) == ("primary", "replica")
```

| Annotation | Proposed construction behavior |
|---|---|
| `bool`, `int`, `float`, `str`, `bytes` | Require the exact built-in type and the [reader scalar domains](../READERS.md#settings-constraint-support). Reject `True` for `int`, integers for `float`, and bytes for `str`. |
| `T \| None`, `Optional[T]` | Accept `None` or check `T`. A field with no default is still required. Both `Annotated[T \| None, rule]` and `Annotated[T, rule] \| None` apply the rule to non-null values. |
| `tuple[A, B]`, `tuple[T, ...]` | Require a tuple. Check fixed positions and arity or each repeated element. |
| `Sequence[T]` | Accept built-in lists and tuples. Store a tuple. Reject strings, bytes, iterators and generators without consuming them. |
| `Mapping[K, V]` | Accept a built-in dict or a previously frozen settings mapping. Check keys and values. Keep a read-only view of a private snapshot. |
| `frozenset[T]` | Require a frozenset and check every element. Use an unordered collection error without an arbitrary element index. |
| Concrete class `C` | Use `isinstance(value, C)`, allowing subclasses. Keep the same instance. A declared enum requires a member. Never construct `C` from a dict, parse a string or traverse its attributes automatically. |

**Collections.** Apply the same rules recursively, including optional elements. Distinguish `Sequence[str] | None` from `Sequence[str | None]`. Snapshot nested containers too. Reject mutable field declarations such as `list[T]`, `dict[K, V]` and `set[T]` with guidance to use `Sequence[T]`, `Mapping[K, V]` or `frozenset[T]`. This keeps stored values consistent with the annotated interface. Preserve the narrower input contract for built-in adapter options.

Check finite depth and aggregate item limits before allocating snapshots. Reject cycles. Fail fast in sequence or mapping insertion order, checking keys before values. Include a bounded path such as `ClientSettings.hosts[1]` or a mapping entry ordinal and key/value role. Omit actual keys and values. Validate default factories and accept the stored snapshots again during `replace()`.

**Custom objects.** The type guarantee covers the reference at construction. A frozen settings object cannot prevent a caller from mutating an arbitrary referenced object. Use stable value objects, let nested Licanius settings validate themselves, and keep live connections and locks on the reader. Use `@lc.settings_check` for additional object invariants. Reusing an instance does not trigger recursive validation.

**Declaration boundary.** Resolve annotations on actual dataclass fields once per class, including inherited and deferred types. Ignore `ClassVar`. Reject unresolved names, bare containers, `Any`, general unions beyond optional types, protocols and unsupported generic forms explicitly before reading values, even for empty inputs. Limit Licanius scalar metadata to individual fields and their optional form. Collection items receive ordinary type checks. Use a settings check for additional item rules. Invalid declarations raise a configuration type error. Invalid supplied values raise `InvalidOptionError`. Missing required constructor arguments retain the generated dataclass `TypeError`.

## Updating and inspecting settings

**Agreed direction.** Use `dataclasses.replace()` to construct a validated variant. Provide `settings.to_dict(*, names="python", include_hidden=False) -> dict[str, object]` for inspecting nested Python values. Use the same [output names](../READERS.md#output-names-and-round-trips) as `normalize()`.

```python
from collections.abc import Mapping
from dataclasses import field, replace

class JobSettings(AppSettings):
    limits: Mapping[str, int]
    token: str = field(repr=False)

job = JobSettings(service="billing", limits={"daily": 100}, token="example")
updated = replace(
    job,
    retry=replace(job.retry, attempts=5),
    limits={**job.limits, "daily": 200},
)
assert job.retry.attempts == 3 and job.limits["daily"] == 100
assert updated.to_dict() == {
    "service": "billing",
    "workers": 4,
    "retry": {"attempts": 5, "delay_seconds": 0.5},
    "limits": {"daily": 200},
}
```

**Replacement.** Replace whole fields. The inner call validates a new retry policy. The outer call reruns the job's checks, including relationships between fields. Unchanged settings instances keep their identity. A failed replacement leaves the original usable. A mapping replaces its predecessor in full. Use explicit unpacking to keep other entries. Reject raw dicts for typed nested settings. Avoid implicit merging, dotted update paths and a second `replace(**changes)` interface. Use `dataclasses.fields()` for field metadata.

**Dictionary output.** Walk declared dataclass fields in order. Read stored values without invoking validators or factories. Reserve `to_dict` as a method name on settings classes.

| Stored value | Result |
|---|---|
| Nested `BaseSettings` | New dict using the same rules at every depth |
| Frozen mapping | New dict with recursively exported keys and values in iteration order |
| Tuple or snapshotted sequence | Tuple with recursively exported elements |
| Frozenset | Frozenset with recursively exported members |
| Scalars, `None`, bytes and enums | Original Python values |
| Other user objects, including ordinary dataclasses | Original references. Do not inspect attributes or invoke deep-copy hooks. |

Omit `field(repr=False)` fields by default, even in nested settings. An explicit `include_hidden=True` includes them throughout. This is a Licanius export convention. Ordinary `dataclasses.asdict()` includes such fields. Visible fields, mapping entries and referenced objects can still contain private data.

Each call creates independent dictionaries. Mutating these dictionaries leaves the settings unchanged. Referenced user objects retain their original mutability. Apply checked traversal limits to the full export. Reject cycles or a conversion that would make a key or set member unhashable with a bounded `TypeError` and no partial result. Keep key and member values out of diagnostics.

Use the result for Python inspection. It may contain non-JSON values and omit hidden fields. Nested dictionaries cannot substitute for typed nested settings in a direct constructor. Leave JSON encoding, merging and general copying outside this interface.

## Constructing settings from a dictionary

**Agreed direction.** Provide one inherited class method, `from_dict(cls, data: Mapping[str, object], /, *, coerce: bool = False) -> Self`. Reserve `from_dict` on settings classes. Return an instance of the class receiving the call, including adapter settings subclasses. The mapping is provided separately so configuration fields named `data`, `names` or `coerce` remain unambiguous. Type checkers can infer the result class. Arbitrary mapping contents require runtime checks.

```python
strict = AppSettings.from_dict({
    "service": "billing",
    "retry": {"attempts": 5},
})
assert strict.retry == RetrySettings(attempts=5, delay_seconds=0.5)

raw = {"service": "billing", "retry": {"attempts": "5"}}
converted = AppSettings.from_dict(raw, coerce=True)
assert converted == strict
assert raw["retry"] == {"attempts": "5"}
```

The first call builds a `RetrySettings` because the field declares that class. The second input fails in strict mode at `AppSettings.retry.attempts`. Direct construction and `dataclasses.replace()` always require a `RetrySettings` object for that field.

**Binding and defaults**

1. At each settings node accept a mapping with exact string keys. Check against the concrete class's inherited and local constructor fields and any [explicit aliases](#settings-field-aliases). Reject unknown, duplicate and non-string keys, including inside nested settings. No path expansion, case folding or implicit merging. Interpret ordinary mapping fields as data with their own declared key and value types.
2. Preserve the difference between omission, an empty mapping and explicit `None`. Omission uses the declared default or factory exactly once, or fails for a required field. A supplied `{}` builds the declared child using its own defaults, without merging a parent-provided default instance. Explicit `None` requires a nullable annotation. A required nullable field still needs a key.
3. Reuse an already validated compatible settings instance by identity. Otherwise recursively construct only the declared `BaseSettings` subclass. Follow optional fields, sequence elements, tuple positions and mapping values under the [ordinary collection rules](#runtime-types-for-settings). Never select classes from input, invoke arbitrary object constructors or turn a mapping into an unrelated dataclass.
4. Bind children before their parent and call each new object's strict constructor once. Leave defaults and factories to that constructor. Run all inherited rules and cross-field checks on the final typed values. No revalidation of existing children and no mutation of caller data. Return only a complete instance.

**Optional scalar conversion**

Use an exact Boolean flag. Propagate it through the supplied tree for this call only. Defaults, factories, existing settings objects, direct construction, replacement and later reader operations keep their own strict semantics. Reuse the records engine's [scalar conversion rules](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/guide/COERCION.md#conversion-rules) for the settings domains below.

| Target | Additional inputs with `coerce=True` |
|---|---|
| `int` | ASCII integer text or a finite integral float in range. Reject `"5.0"`, fractional floats and booleans. |
| `float` | Valid finite numeric text or an integer exactly representable as a float within the supported source range. |
| `bool` | Integers 0 and 1 or ASCII text `"0"`, `"1"`, `"true"` and `"false"` with case-insensitive words. Reject arbitrary truthy values. |
| Other targets | Keep strict representations for strings, bytes, enums, custom objects and containers. Never interpret `"null"` or an empty string as `None`. |

Apply the existing 128-character numeric and Boolean text limit before trimming surrounding ASCII whitespace. Convert eligible collection values recursively. Keep mapping keys and frozenset members strict to prevent collisions. Preserve the [settings domain and constraint checks](../READERS.md#settings-constraint-support) after conversion. A parsed `"0"` still fails a positive bound.

**Failures and reuse.** Fail fast with `InvalidOptionError` for invalid mapping data, including unknown or missing keys. Include a bounded path of declared field names and indexes, a stable reason and the expected type or failed constraint. Use entry ordinals for unknown or dynamic keys. Omit raw input values. Preserve class declaration errors and unrelated factory or callback exceptions. Direct constructors retain the usual missing-argument `TypeError`. Share depth, item and cycle checks across the whole input. Budget temporary conversion storage separately and avoid a report, synthetic row or reader.

**Dictionary round trips.** A complete `job.to_dict(include_hidden=True)` can rebuild the example via `JobSettings.from_dict(...)`. The default export omits `token`, so importing it fails for the missing required field. Hidden fields with defaults take those defaults when omitted. Export preserves no runtime subclass tags. Promise equality only for supported, fully represented fields whose declared types can reconstruct the values.

## Settings field aliases

**Agreed direction.** Declare one external name with `lc.Alias(name)` in a field's `Annotated` metadata. Optionally list additional input spellings with `accept=("DB_HOST",)`. The Python field name remains the constructor argument, attribute, replacement keyword and diagnostic path. Settings use aliases only in `from_dict()` and `to_dict()`. The [reader design](../READERS.md#aliases-across-readers) shares this naming convention with validation models.

```python
from dataclasses import replace
from typing import Annotated
import licanius as lc

class DatabaseSettings(lc.BaseSettings):
    host: Annotated[str, lc.Alias("dbHost", accept=("DB_HOST",)), lc.NotBlank()]
    port: Annotated[int, lc.Alias("dbPort"), lc.Range(1, 65_535)] = 5432

class ServiceSettings(lc.BaseSettings):
    database: Annotated[DatabaseSettings, lc.Alias("db")]

config = ServiceSettings.from_dict({"db": {"DB_HOST": "local"}})
assert config.database.host == "local"
assert config.to_dict() == {"database": {"host": "local", "port": 5432}}
external = config.to_dict(names="alias")
assert external == {"db": {"dbHost": "local", "dbPort": 5432}}
assert ServiceSettings.from_dict(external) == config
assert replace(config.database, port=5433).port == 5433
```

**Input.** Accept the primary alias or an explicitly listed alternative in both strict and coercing calls, plus the Python name when the alias sets `allow_name=True`. An unaliased field uses its Python name. Match complete, case-sensitive strings. Whitespace, punctuation and Unicode spelling are significant. A dot in a declared alias is literal. An uppercase alias never reads the environment. No generated variants or fallback to similarly named fields.

Resolve the keys at each node in mapping order before converting its values, applying defaults or constructing children. Reject the first unknown key or second occurrence of a resolved field with `InvalidOptionError`, even when both values are equal. A Python dict cannot retain repeated identical keys that were already overwritten before the call. Check missing required fields in declaration order after binding. Use declared Python paths for known fields and bounded entry ordinals for unknown keys.

| Input at the database node | Outcome |
|---|---|
| `{"DB_HOST": "a", "dbPort": 5433}` | Valid. Different fields can use different declared spellings. |
| `{"dbHost": "a", "host": "a"}` | `forbidden_name` at `database.host`, since the field does not set `allow_name=True`. |
| `{"DB_HOST": "a", "dbHost": "b"}` | `duplicate_field` at `database.host` before value validation. |
| `{"dbhost": "a"}` | `unknown_field` at the first entry under `database`, even with `coerce=True`. |
| `{"dbHost": "a", "dbPort": "5433"}` | Strict type error at `database.port`. Accepted with `coerce=True`. |

**Output.** Apply the [shared naming choice](../READERS.md#output-names-and-round-trips) and `include_hidden` recursively to settings inside collections. Keep declaration order and leave user mapping keys untouched. Hidden fields stay hidden regardless of spelling unless explicitly included.

**Declaration checks.** Prepare a lookup of accepted and forbidden keys and retain the Python name and any primary alias per field on the concrete settings class. Include inherited and hidden constructor fields. Each accepted spelling must identify exactly one field in that class. Reject empty names, non-string names, alternatives that repeat an accepted spelling, multiple alias markers and collisions with another field's Python name, primary alias or alternative. Check these even when an optional field is missing. Separate nested classes have separate name spaces.

**Inheritance.** Changing a default or adding constraints preserves the inherited alias. A new `Alias` replaces the entire inherited name declaration while preserving the field's validation rules. To keep a previous spelling, list it in `accept`. A primary alias equal to the Python name is rejected, as on [validation models](../READERS.md#external-only-fields). To stop using an inherited alias, redeclare the field without `Alias`, which restores Python-name input and output. Reject conflicting aliases from independent parents unless the child makes an explicit choice. Keep instance-specific input spellings out of the cache.

## External-only and nested names

Apply [external-only field rules](../READERS.md#external-only-fields) before defaults. Reject a Python input key that the field does not accept with `InvalidOptionError`, including when the alias is also present. Constructors and replacement keep Python names. Alias output must round-trip complete restricted fields.

```python
class PartnerSettings(lc.BaseSettings):
    api_url: Annotated[str, lc.Alias("apiUrl")]

settings = PartnerSettings(api_url="https://example.org")
assert PartnerSettings.from_dict(settings.to_dict(names="alias")) == settings
assert settings.to_dict() == {"api_url": "https://example.org"}
```

**Settings.** Apply `names` and `include_hidden` independently through nested settings, including those inside tuples and mappings. A mapping entry key is user data. Only declared fields inside its values receive aliases. For instance, the key `"eu.west"` stays literal in the following export.

```python
from collections.abc import Mapping

class RegionSettings(lc.BaseSettings):
    by_region: Annotated[Mapping[str, PartnerSettings], lc.Alias("byRegion")]

regions = RegionSettings(by_region={"eu.west": settings})
assert regions.to_dict() == {"by_region": {"eu.west": {"api_url": "https://example.org"}}}
assert regions.to_dict(names="alias") == {
    "byRegion": {"eu.west": {"apiUrl": "https://example.org"}}
}
assert RegionSettings.from_dict(regions.to_dict(names="alias")) == regions
```

## Proposed acceptance checks

- Set depth and aggregate item ceilings for construction and export. Compare independent examples at exact limits and one over. Verify strict scalar construction remains available with only the base package installed.
- Run the standalone application settings example in a clean base install. Verify nested defaults, parent replacement, inherited checks and failure on a raw nested dict, zero workers and a zero retry delay with concurrent retries. Assert no reader creation or source access. Confirm application settings have no format options and cannot replace required adapter settings.
- Check plain annotations without native scalar preparation. Cover missing versus null arguments, both optional metadata spellings, nullable collections versus nullable elements, wrong tuple arity, nested keys and values, unordered errors and mutable declarations. Verify snapshots survive caller mutation and `replace()`. Test cycles, exact depth and item ceilings, one over each limit, and zero iterator pulls on rejected sources. Check user classes, subclasses, enum members, unrelated objects and nested settings without calling constructors or traversing object attributes. Reject unsupported annotations even with empty or null defaults. Keep actual values and mapping keys out of diagnostics.
- Exercise nested replacements, parent rule failures, full mapping replacement and explicit key updates. For [dictionary output](#updating-and-inspecting-settings), check field order, hidden fields at each level, snapshot independence, nested settings inside tuples and mappings, preserved custom object identity, cycles, budget failures and unhashable converted keys or members. Verify zero validation callbacks, factories or deep-copy hooks on export.
- Test `from_dict()` with strict construction and recursive opt-in conversion independently. Verify concrete subclass return typing, child identity, omission versus null versus empty mappings, declared child defaults, nested sequences and mappings, strict keys and set members, and single execution of factories and checks. Compare converted values and errors with independent scalar expectations. Include invalid tokens, precision loss, post-conversion constraint failures, unknown fields, bounded paths, cycles and shared traversal ceilings. Verify input immutability, incomplete hidden-field exports and complete supported round trips. Keep direct construction and replacement strict.
- For [settings field aliases](#settings-field-aliases), check that all accepted spellings map to one field and complete values round-trip under each naming choice when every Python name is accepted. Test duplicate spellings in both orders, equal values, unknown names before defaulting or conversion, literal dots, hidden fields, inherited conflicts, renamed aliases and nested settings in mappings whose keys must remain unchanged. Confirm constructor signatures and replacement keywords use only Python names. Check the `names` literal choices in mypy and Pyright. Reject `None`, Booleans and misspellings at runtime.
- Check output with all three naming modes on the region example. Keep arbitrary mapping keys literal and preserve hidden fields only when requested. Measure retained snapshots, transient copies and error paths separately from reader budgets.
