# SolPQ SDK platform compatibility matrix

SolPQ tracks post-quantum transaction ([SIMD-0759](https://github.com/solana-foundation/solana-improvement-documents/blob/main/proposals/0759-typed-transaction-signers.md) TxV2) support across platforms and capabilities without conflating pinned source progress, published releases, upstream claims, and OS cryptographic provider limits.

## Published surfaces and exports

- Web views: `/interop/#platform-matrix` (all tracked SDK builds) and `/repositories/bmresearch/solnet/#platform-compatibility` (Solnet source vs NuGet detail and per-fixture receipt).
- Machine-readable JSON: `/sdk-platform-matrix.json` and embedded under `sdkPlatformMatrix` in `/interop.json`.
- Tabular CSV: `/sdk-platform-matrix.csv` (one row per SDK build, platform, and capability).
- Dated Solnet verification receipt: `/solnet-txv2-receipt.json` (source file `data/solnet-txv2-receipt.json`).

## Dimensions and status taxonomy

Every SDK build entry in `data/sdk-platform-matrix.json` records a 5 × 8 grid:

- **Platforms**: `macos`, `linux`, `windows`, `browser`, `mobile` (iOS / Android).
- **Capabilities**: `decode`, `serialize`, `address_derivation`, `keygen`, `sign`, `verify`, `mixed_signers`, `edgenet_finalization`.
- **Channels**: `release` (published registry package), `source` (pinned upstream Git SHA), and `experimental` (prerelease preview package). Pinned source and experimental entries never override published repository scores.

Each capability cell uses one of seven statuses:

| Status | Meaning |
| --- | --- |
| `tested_pass` | Independently executed and passed in a SolPQ harness on that platform. |
| `tested_fail` | Independently executed in a SolPQ harness and rejected or failed by the SDK. |
| `tested_blocked` | Independently executed; blocked by an OS or runtime crypto provider gap (for example `PlatformNotSupportedException` when `.NET` `MLDsa.IsSupported` is `false`), not a parser rejection. |
| `upstream_reported` | Reported in pinned upstream source or documentation; not independently re-executed by SolPQ. |
| `documented_unsupported` | Explicitly unsupported by official runtime, platform, or package documentation. |
| `untested` | Not independently tested by SolPQ on that platform and capability. |
| `na` | Not applicable to the SDK or runtime target. |

Never substitute upstream CI runs for independent SolPQ harness results.

## .NET `MLDsa.IsSupported` platform gate (Solnet)

Official `bmresearch/Solnet` commit `545c32b4169cc24226dd87157db887cf9e2a6e05` adds experimental TxV2 support (`VersionedTransaction.V2.cs`) and delegates FIPS 204 ML-DSA-44 operations (`MlDsa44Account.cs`) to `.NET 10` `System.Security.Cryptography.MLDsa`.

Per [Microsoft's cross-platform cryptography matrix](https://learn.microsoft.com/en-us/dotnet/standard/security/cross-platform-cryptography#ml-dsa) and [`MLDsa.IsSupported`](https://learn.microsoft.com/en-us/dotnet/api/system.security.cryptography.mldsa.issupported):

- **Linux**: requires **OpenSSL 3.5.0+** (`MLDsaOpenSsl`). Older OpenSSL builds (such as Ubuntu 24.04's OpenSSL 3.0.13) return `MLDsa.IsSupported == false`.
- **Windows**: requires **Windows 11 Insiders (Latest)** with CNG PQC support (`MLDsaCng`).
- **Apple (macOS, iOS, MacCatalyst), Android, Browser WASM**: documented unsupported (`MLDsa.IsSupported == false`).

Without a native ML-DSA provider, Solnet can still decode and reserialize TxV2 wires, derive ML-DSA-44 addresses via `MlDsa44Account.TryDeriveAddress`, and sign/verify Ed25519-only V2 transactions. Native ML-DSA keygen, signing, verification, and mixed-signer signing throw `PlatformNotSupportedException`.

## Reproducing the isolated Solnet verification

`scripts/verify_solnet_txv2.py` clones only the official `bmresearch/Solnet` repository at the pinned 40-character SHA into a disposable credential-free temporary directory, builds SolPQ's offline C# verification harness against `src/Solnet.Rpc` and `src/Solnet.Wallet` (without executing any upstream scripts or contributor tests), and separately tests published NuGet `Solana.Rpc` `10.0.0`. In Docker mode, the compiled binaries execute with `--network=none`.

```sh
# Linux with OpenSSL 3.5.10 (MLDsa.IsSupported = true) + NuGet 10.0.0 comparison
python3 scripts/verify_solnet_txv2.py \
  --commit 545c32b4169cc24226dd87157db887cf9e2a6e05 \
  --docker-image mcr.microsoft.com/dotnet/sdk:10.0-alpine \
  --target-framework net10.0

# Linux with OpenSSL 3.0.13 (MLDsa.IsSupported = false; confirms OpenSSL 3.5+ boundary)
python3 scripts/verify_solnet_txv2.py \
  --commit 545c32b4169cc24226dd87157db887cf9e2a6e05 \
  --docker-image mcr.microsoft.com/dotnet/sdk:10.0 \
  --target-framework net10.0 \
  --skip-nuget

# macOS local isolated sandbox (MLDsa.IsSupported = false) + NuGet 10.0.0 comparison
python3 scripts/verify_solnet_txv2.py \
  --commit 545c32b4169cc24226dd87157db887cf9e2a6e05 \
  --target-framework net11.0
```

## Extending the matrix for another SDK

1. Run an isolated, offline, credential-free harness against `compat/wires.json` (and `compat/pq-vectors.json` where cryptographic signing/verification is implemented) and save a dated receipt under `data/`.
2. Add a separate entry in `data/sdk-platform-matrix.json` for each tested `release`, `experimental`, or pinned `source` revision, filling all 5 platforms × 8 capabilities honestly (`untested` where not run).
3. Run `python3 -m unittest tests.test_sdk_platform_matrix`, `python3 scripts/check_public.py`, `pnpm typecheck`, and `pnpm reports`. Verify the SDK platform matrix browser spec in the site release gate.
