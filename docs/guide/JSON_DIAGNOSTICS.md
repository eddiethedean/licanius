# JSON diagnostics and limits

`lc.json.read(data).validate` and `lc.json.read(data).normalize` take exact built-in `bytes` containing one UTF-8 JSON array. A completed scan can produce an invalid `ValidationReport`. A framing, document, or resource error raises and leaves the call without a partial report or normalized result.

## Document errors

Read `JsonDocumentError.code` and `byte_offset`. Offsets start at zero and count bytes in the original payload. A multibyte character can make the byte offset differ from the character position.

| Code | Offset | What to check |
|---|---|---|
| `invalid_framing` | First non-whitespace byte when the root fails to open an array | Supply a single array. If your input is NDJSON or a single object, choose an explicit parsing and batching step. |
| `invalid_json` | First unexpected grammar byte, or the input length on unexpected end | Check syntax and encoding upstream, including delimiters, escapes, comments, and trailing commas. |
| `invalid_utf8` | Start of the ill-formed byte sequence | Check the producer encoding and transport. |
| `invalid_key_unicode` | Opening backslash of an unpaired surrogate escape in a key | Correct the key in the source object. |
| `duplicate_key` | Opening quote of the repeated decoded key | Fix the object so each decoded key appears once. Keys are compared after decoding escapes, including inside ignored values. |
| `trailing_input` | First non-whitespace byte after the closing array bracket | Send one document per call. |

A valid non-object array element produces `invalid_row`. An object or array in a declared scalar field produces `type_mismatch` after the subtree passes syntax and parser checks. A syntactically valid unpaired surrogate escape in a declared text value produces `invalid_unicode`. An earlier field finding does not suppress a later document error. [Field diagnostic codes](../API.md#diagnostic-codes)

## Resource limits

`LimitExceededError` exposes `limit_name` and `limit`. Limits are inclusive and apply to strict, report-only coercion, and normalization.

| `limit_name` | Limit | What to change |
|---|---:|---|
| `max_rows` | Caller-supplied. With `None`, validation has no row ceiling and normalization allows 1,000,000 rows. | Supply a smaller valid array or deliberately choose a higher row limit. Every element counts, including `invalid_row`. |
| `max_record_bytes` | 1,048,576 | Reduce the encoded size of individual elements. The count includes internal whitespace and excludes separators and whitespace between rows. |
| `max_string_token_bytes` | 262,144 | Shorten an encoded key or string token, including its quotes and escapes. |
| `max_number_token_bytes` | 1,024 | Supply a number within the allowed encoded token length, including sign, fraction, and exponent. |
| `max_depth` | 32 | Reduce open object and array nesting below the root array. The row object has depth one. |
| `max_record_members` | 4,096 | Reduce the total object members across the element, including any nested objects. |

At `max_rows`, the scanner can accept a valid closing bracket and end of input. If another element can begin, it raises the row limit before scanning the rest of that element. An invalid separator, trailing comma, or unexpected end before a value starts remains a document error. The parser checks record bytes first when the same byte crosses another per-element limit. Ignored values still count toward parser limits. Add a caller-side byte limit for the whole document. [Production recipe](PRODUCTION.md#validate-a-bounded-json-file)

For `MemoryBudgetError`, check `required_bytes` and `budget_bytes` and estimate with the reader using the call's `operation`, `coerce` and options. A cap of zero keeps exact issue counts without any retained details. Since 0.16.0, request `lc.ValidationOptions(summarize=True)` for exact grouped counts on standalone documents, including at cap zero. The default is `failure_summary=None`. A document error aborts the scan without a report. [Workspace options](RESOURCES.md#workspace-options) · [JSON methods](../API.md#validate)
