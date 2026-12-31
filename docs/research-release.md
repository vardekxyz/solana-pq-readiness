# SolPQ research v1.0.0 · draft release notes

This edition packages the evidence behind the Solana post-quantum and Constellation indexes. The [research guide](research.md) connects each published result with its inputs and reproduction steps.

- Export a reviewed commit with the [version 1 contract](web-export.md). Each file has a byte count and SHA-256 digest. The manifest records both observation times and repository counts.
- Generate repository badges and JSON locally with `pnpm reports`. Hosted report URLs and the public rescore form remain unchanged.
- Replay the recorded scoring decisions, SDK compatibility checks and validator observations without installing the dashboard. The research repository records its [provenance](provenance/README.md), [MIT license](../LICENSE) and [asset notices](../NOTICE).

## Reading the evidence

Consult the [snapshot summary](../README.md#current-snapshot) for coverage and dates. An untested reader is distinct from a failed build. An offline transaction round trip cannot establish validator acceptance. A saved result applies to the tested revision until retested.

## Maintainer checklist before publication

Confirm the reviewed main commit and both index timestamps. Verify the signed source, scanner and proof suites, locked compatibility checks, export reproduction and public file guard. Confirm the hosted site serves the same inputs and that both browser widths, rescore links, badges and rollback plan passed review. Record the exact source SHA and manifest digest in the release description. Publish only after separate release approval.
