# Security policy

## Report a vulnerability

Send details through [GitHub private vulnerability reporting](https://github.com/eddiethedean/licanius/security/advisories/new) when GitHub offers that form. If you need a private channel, open an [issue requesting a private maintainer contact](https://github.com/eddiethedean/licanius/issues/new) and share only the contact request publicly. Keep vulnerability details, credentials, and private data for the private conversation.

In the private report, include the Licanius version, runtime (Node.js or Python), OS and architecture, the producer and its version, the observed impact, and the smallest safe reproduction you can share. For Node.js include the npm package version, validation method, Arrow JS version when used and whether trusted reads were enabled. Use synthetic inputs wherever possible.

See [Compatibility and support](docs/guide/COMPATIBILITY.md) for release scope and the published support policy. Disclosed fixes are listed in [GitHub security advisories](https://github.com/eddiethedean/licanius/security/advisories) or the [changelog](CHANGELOG.md).

## Operating boundary

Use trusted CPU Arrow exporters. NumPy views and other writable aliases must stay stable during validation. The caller controls producer lifetime, callback behavior, concurrent writers, and any external process isolation. See [Arrow ownership](docs/guide/ARROW.md#input-and-ownership).

The workspace budget accounts for managed native validation capacity. Use application-level limits for concurrent calls and producer deadlines, and account for source and returned objects separately. Validation reports omit cell payload values. Source-derived names, the outer `ProducerError` message, and chained exceptions can carry upstream text. [Production guidance](docs/guide/PRODUCTION.md)
