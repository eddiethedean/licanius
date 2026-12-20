---
tags:
  - Planned work
search:
  boost: 0.25
---

# Future phase — standalone formats

**Unscheduled proposal.** Part of the [reader API follow-ups](../../ROADMAP.md#reader-api-follow-ups). Version, implementation and release approval are pending.

**Agreed direction.** Encoding and decoding are independent capabilities. A format can offer either or both. Reuse one immutable object when the settings and representation agree. Readers require only the input direction. The existing [reader binding](../READERS.md#reader-format-binding) remains private. Accepting a standalone protocol never authorizes a field callback.

For example, a future JSON adapter could expose two standalone operations on the same object used in `formats`. Each call handles one in-memory value. The JSON encoder returns UTF-8 bytes, so a destination requiring text can explicitly decode those bytes as UTF-8.

```python
import licanius.json as json

fmt = json.JsonFormat()
payload = fmt.encode({"itemCount": 2}, max_output_bytes=1024)
assert fmt.decode(payload) == {"itemCount": 2}
text = payload.decode("utf-8")
```

To validate the [receipt](../READERS.md#normalized-embedded-values) and then prepare its cleaned field for storage, use the reader for all model decisions. The encoder sees only the projected value.

```python
import licanius as lc

reader = lc.records.read_one(row, formats={"data": fmt})
report, result = reader.normalize(Receipt, coerce=True, names="alias")
if report.valid and result is not None:
    stored = {**result, "data": fmt.encode(result["data"]).decode("utf-8")}
```

**Agreed direction.** Use independent structural protocols for standalone encoding and decoding. A custom implementation provides the method it supports. Type checkers can distinguish accepted input and returned output without registration, a capability flag or a mandatory base class. A decoder can accept several representations while an encoder always returns one. The signatures below use the immutable [decode context](custom-decoders.md#decode-context-and-standalone-calls).

```python
from typing import Protocol, TypeVar
from licanius import DecodeContext

InputT = TypeVar("InputT", contravariant=True)
OutputT = TypeVar("OutputT", covariant=True)

class Decoder(Protocol[InputT, OutputT]):
    def decode(
        self, source: InputT, /, *, context: DecodeContext = ...
    ) -> OutputT: ...

class Encoder(Protocol[InputT, OutputT]):
    def encode(
        self, value: InputT, /, *, max_output_bytes: int = ...
    ) -> OutputT: ...
```

| Operation | Responsibility |
|---|---|
| `fmt.decode(payload)` | Parse one supported representation. Preserve supplied keys. No model, rules, aliases or implicit conversion. |
| `reader.validate(Model)` and `reader.normalize(Model)` | Bind a decoder to a model, check source tokens and rules, share reader limits and report paths, and produce decoded output only for normalization. |
| `fmt.encode(value)` | Serialize the supplied value as given. No model lookup, key renaming, projection or implicit fallback to strings. |

## Do formats need a base class?

**Agreed direction.** Publish the two protocols with the standalone API. Omit a public `BaseFormat`. A reader owns a session, cleanup and pass accounting. A standalone format has no equivalent shared workflow. An empty base class adds an inheritance requirement, and a base providing both methods would make a one-way implementation appear to support the missing direction. Keep shared implementation helpers private to adapters.

A custom author can write an ordinary immutable class. Only code that consumes an arbitrary encoder needs to mention `Encoder`. This example limits ASCII output to the requested number of bytes. Each accepted character uses exactly one byte.

```python
from dataclasses import dataclass
import licanius as lc

@dataclass(frozen=True, slots=True)
class AsciiEncoder:
    def encode(
        self, value: str, /, *, max_output_bytes: int = 1024
    ) -> bytes:
        if type(max_output_bytes) is not int or max_output_bytes < 0:
            raise ValueError("Invalid output limit")
        if len(value) > max_output_bytes:
            raise ValueError("Output limit exceeded")
        return value.encode("ascii")

def encode_label(encoder: lc.Encoder[str, bytes], label: str) -> bytes:
    return encoder.encode(label, max_output_bytes=64)

assert encode_label(AsciiEncoder(), "ready") == b"ready"
```

## Proposed acceptance checks

Verify independent encoder-only and decoder-only implementations with mypy and Pyright. Before releasing the decoder protocol, settle the shared context signature with the [custom decoder phase](custom-decoders.md). A standalone call needs no reader wrapper or collection builder.

For a custom standalone decoder that produces an exact dict, `lc.records.read_one(decoder.decode(payload)).validate(Model)` checks the resulting dict. The caller owns decoding costs and errors, and validation cannot recover discarded source information.

**Questions to settle before adoption.** Specify each adapter's supported domains, document framing and precision, especially JSON numbers, binary, decimals and timestamps. Test `decode(encode(value))` for the supported lossless subset. Do not promise original whitespace or byte identity. Use finite limits per standalone call with checked output charges, parser depth and workspace bounds. Raise a bounded exception on malformed input, unsupported values or limit failure, with no partial value. Do not run an extra standalone decode inside validation. Decide separately whether direct parsing adds enough value for users who already have a reader.
