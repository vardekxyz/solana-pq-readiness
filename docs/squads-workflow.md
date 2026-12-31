# One token transfer, two ways to approve it

[Compare the workflows](https://solpq.xyz/research/#squads-workflow) · 30 December 2026 UTC

For three approvals, direct SPL Token multisig puts all three signatures in 11,521 bytes. Squads v4 can spread them over three transactions of 4,218, 3,920 and 4,133 bytes. The largest shrinks by 7,303 bytes while the total grows by 750. These are local serialized lengths for a specific model. No wallet, RPC, signing or submission is involved.

## Hold the payment and threshold fixed

Transfer one token (1,000,000 base units, six decimals) between existing accounts with TransferChecked. Use three distinct members A, B and C, no delegate, no spending limits or administrative changes, and either A+B or A+B+C consenting. All members use modeled ML-DSA-44 slots. Each route starts with its authority configured and funded. Moving an existing balance or changing its owner is outside the comparison.

* **Direct** uses the [Token program's multisig owner check](https://github.com/solana-program/token/blob/a33cf713bb4372a7fdfd530deb43d72db6c5b939/program/src/processor.rs#L989). M members sign one shared message before its lifetime expires. The multisig account itself contributes no signature. Extra signatures on a single-owner payment would not enforce this policy.
* **Squads** gives a vault PDA token authority. A stores the transfer and opens an active [proposal](https://docs.squads.so/main/development/typescript/instructions/create-proposal) for transaction index 1. Creation grants zero votes. Each member votes once. The last voter executes after quorum. Squads supplies the vault signer privilege to Token through invoke_signed. No private key or outer signature belongs to the vault. The threshold protects the same action, but the owner address, program trust, persistent votes, cancellation rules and [permissions](https://docs.squads.so/main/development/cli/commands) differ.
* **Separate calls** use one outer transaction per instruction. **One voter per batch** combines both creates and A's approval, leaves B's vote separate for 3-of-3, and combines final approval with execution. This assumes full permissions, a zero time lock and successful instructions. If execution fails in the last batch, the final vote also rolls back. A separate executor or nonzero lock can require another transaction. Votes can be prepared independently once the proposal is active. Execution depends on approved state. Transaction count gives neither slot count nor elapsed time.

## Member pays the fee

| Approvals | Route | Transactions | Signatures per transaction | Peak B | Total B | Base lamports | Fits 8 / 12 KiB |
|---|---|---:|---|---:|---:|---:|---|
| 2 of 3 | Direct | 1 | 2 | 7,754 | 7,754 | 10,000 | Yes / Yes |
| 2 of 3 | One voter per batch | 2 | 1, 1 | 4,218 | 8,351 | 10,000 | Yes / Yes |
| 2 of 3 | Two together | 1 | 2 | 8,181 | 8,181 | 10,000 | Yes / Yes |
| 2 of 3 | Separate | 5 | 1, 1, 1, 1, 1 | 4,144 | 20,063 | 25,000 | Yes / Yes |
| 3 of 3 | Direct | 1 | 3 | 11,521 | 11,521 | 15,000 | No / Yes |
| 3 of 3 | One voter per batch | 3 | 1, 1, 1 | 4,218 | 12,271 | 15,000 | Yes / Yes |
| 3 of 3 | Two together | 2 | 1, 2 | 7,915 | 12,133 | 15,000 | Yes / Yes |
| 3 of 3 | Separate | 6 | 1, 1, 1, 1, 1, 1 | 4,144 | 23,983 | 30,000 | Yes / Yes |

**Two together** puts A and B on one transaction for 2-of-3. Only 11 B remain at 8 KiB. Even an Ed25519 sponsor pushes it over. For 3-of-3, A submits the first batch and B and C co-sign the final batch. This saves one transaction and 138 B over one voter per batch. Co-signers must coordinate on the same message. These are candidate schedules, without any guarantee of execution or global optimality.

A pays on direct transfers. The first acting member in each Squads transaction pays its fee. A separate nonvoting sponsor adds one address and one signature to **every** transaction, or 97 B for Ed25519 and 3,766 B for ML-DSA-44. Direct 3-of-3 plus an ML-DSA-44 payer reaches 15,287 B. With one voter per batch, Squads peaks at 7,984 B with that payer, leaving 208 B at 8 KiB. An Ed25519 sponsor retains a classical signing dependency.

Assume [5,000 lamports per signature](https://solana.com/docs/core/fees), zero priority fees, no retries or tips. Fees for oversize cases are hypothetical. A also funds the Squads transaction and proposal even with a sponsor. Their [account sizes](https://github.com/Squads-Protocol/v4/tree/8c41b259aea113d2160f2581498262e32c440dba/programs/squads_multisig_program/src/state) are 87 + 198 = 285 B and 58 + 3 × (4 + 3 × 32) = 358 B. Direct adds no accounts. Obtain a cluster-specific deposit by summing [minimum balances](https://solana.com/docs/rpc/http/getminimumbalanceforrentexemption) at those two lengths. For example, at an assumed 6,960 lamports per byte including 128 overhead bytes per account, that is 6,257,040 lamports locked. No live rent quote or refund is assumed. [Account closure](https://github.com/Squads-Protocol/v4/blob/8c41b259aea113d2160f2581498262e32c440dba/programs/squads_multisig_program/src/instructions/transaction_accounts_close.rs) has its own conditions and rent collector.

## Reproduce the 24 cases

Use Node 22, pnpm 9.15.9 and Python 3.11+ at the repository root.

```sh
pnpm install --frozen-lockfile --ignore-scripts
npm ci --ignore-scripts --prefix compat/js --no-audit --no-fund
pnpm edgenet:prepare
python3 scripts/squads_workflow.py
git diff --exit-code -- public/squads-workflow.json
python3 -m unittest tests.test_squads_workflow
node compat/js/squads-workflow.mjs
```

The [ledger](../scripts/squads_workflow.py) counts 42 framing bytes, 32 per distinct key, then four per instruction plus account indexes and data. A's two roles retain both indexes. The [Squads v4 instructions](https://github.com/Squads-Protocol/v4/tree/8c41b259aea113d2160f2581498262e32c440dba/programs/squads_multisig_program/src/instructions) use 199, 17, 9 and 8 data bytes for storage, proposal, vote and execution. Storage includes the 184 B compact inner message. Execution passes five remaining keys. No lookups, ephemeral signers, memo or config fields are requested. Two 3,734 B slots leave 724 B at 8,192 B. Three leave 1,086 B at 12,288 B. Four exceed both limits before the message.

The [independent fixture](../compat/js/squads-workflow.mjs) builds instructions using locked SPL Token 0.3.11 and Squads 2.1.4, derives PDAs locally, checks the compact key order against the compiled transfer and supplies the key list to the generated execute builder, and compiles static keys with web3.js 1.99.0. It passes those instructions to the [V2 serializer](../lib/sdk/txv2.ts), checking signer identities, message lengths and full lengths against the [JSON](../public/squads-workflow.json). All 63 transaction instances matched. The default 8,192 B guard rejects larger payloads. Oversize mode measures them for comparison only. Placeholder keys and zero-filled signature fields are invalid for submission. The test says nothing about account state, compute, wallet support, validator acceptance or finality.

## Keep the samples separate

[Toly's comment](https://x.com/toly/status/2137299181408862677) prompted the comparison. The [reply](https://x.com/nykdotdev/status/2137300135440683252) cited an earlier 79.1M sample. The [frozen 24 hours](../public/laserstream.json) ending December 27 instead contain 153,805,712 measured non-votes, 162,447,473 signer slots and 3,455,785 of 4,042,628 modeled overflows brought under the larger cap (85.48%). Neither aggregate identifies multisig thresholds.

The [weekly direct-call sample](https://solpq.xyz/research/#squads-signers) contains 47 one-signature, 14 two-signature and nine three-signature transactions across 65 blocks. It does not join proposal histories. The [transactions replay](https://solpq.xyz/transactions/#saved-replay) uses another block sample. A 12,300 B video illustration is 12 B over the proposal. Without its wire we cannot attribute that size to a threshold, program or signer mix.

## Upstream checks on 30 December 2026 UTC

* **Merged documents.** [0759](https://github.com/solana-foundation/solana-improvement-documents/pull/759) defines typed transaction signers. [0772](https://github.com/solana-foundation/solana-improvement-documents/pull/772) concerns consensus safety. The [repository](https://github.com/solana-foundation/solana-improvement-documents/tree/eeeeb966deb9169b19a81cb03368b981b8d1cb31/proposals) labels them Idea and Draft respectively.
* **Open proposals.** [0791](https://github.com/solana-foundation/solana-improvement-documents/pull/791) proposes 12 KiB for V1/V2. [0792](https://github.com/solana-foundation/solana-improvement-documents/pull/792) proposes message-hash entry leaves. [Draft PR 798](https://github.com/solana-foundation/solana-improvement-documents/pull/798) proposes irreversible enrollment of existing addresses under rotatable signing authority. It is unnumbered and contributes no slots to this model.
* **Consensus prototypes.** [Dean Little's post](https://x.com/deanmlittle/status/2137079108664475666) concerns epoch stakes. Blueshift's [program](https://github.com/blueshift-gg/epoch-stakes-program/tree/f6ffef9d5f5fced852d02754ed34d48e6a2d6999) mirrors stake sets and its [crank](https://github.com/blueshift-gg/epoch-stakes-crank/tree/9b1996df38a926bf80f19126c73d82fac555086d) refreshes them. [Afterglow](https://github.com/blueshift-gg/afterglow/tree/3fa975688c64221ed8384938f4bbae6736d82320) describes Falcon-512 checkpoints every 64 slots with a 60% stake threshold. That threshold counts stake, unlike a wallet vote count. Deployment and quorum participation were not verified.
* **Validator code.** [Agave 17704](https://github.com/anza-xyz/agave/pull/17704) is draft validator key and vote-registration CLI work. [Firedancer 13286](https://github.com/firedancer-io/firedancer/pull/13286) merged stubs on December 30, after [26.12.2](https://github.com/firedancer-io/firedancer/releases/tag/v26.12.2). [13202](https://github.com/firedancer-io/firedancer/pull/13202) remains open with a stub verifier. [Agave releases](https://github.com/anza-xyz/agave/releases) distinguish 4.5.2 from 5.0.0-beta.0.
* **Client code and releases.** [Kit 2324](https://github.com/anza-xyz/kit/pull/2324) and [2325](https://github.com/anza-xyz/kit/pull/2325) are open mixed-payer and planning tests. [web3.js 4177](https://github.com/solana-foundation/solana-web3.js/pull/4177) merged a constants refactor. [4180](https://github.com/solana-foundation/solana-web3.js/pull/4180) and [4181](https://github.com/solana-foundation/solana-web3.js/pull/4181) remain open wallet adapter work. npm latest stayed at [Kit 8.7.0](https://www.npmjs.com/package/@solana/kit/v/8.7.0) and [web3.js 3.2.1](https://www.npmjs.com/package/@solana/web3.js/v/3.2.1). The [December 29 tests](../REFRESH.md) read 0/4 V2 wires on both stable builds and 4/4 on the named experimental builds. No new release replay here.
* **Delivery and wallets.** Checked [Yellowstone gRPC 18.0.2+solana.4.5.0](https://github.com/rpcpool/yellowstone-grpc/releases/tag/v18.0.2%2Bsolana.4.5.0), [Jet 18.1.1](https://github.com/rpcpool/yellowstone-jet/releases/tag/v18.1.1), [Jito-Solana 4.5.2-jito](https://github.com/jito-foundation/jito-solana/releases/tag/v4.5.2-jito), [Jito TS](https://github.com/jito-labs/jito-ts/tree/77e94053c4293de71e100b8b42b592ad7d2e567d), [Squads v4](https://github.com/Squads-Protocol/v4/tree/8c41b259aea113d2160f2581498262e32c440dba) and its separate [smart account reader](https://github.com/Squads-Protocol/smart-account-program/tree/339f2e281b068afd6d93cb68930f746f8b0aa192). [V2 shred fields](https://github.com/rpcpool/yellowstone-grpc/pull/727) do not establish typed transaction delivery. Only the local Squads builders were exercised for this comparison.
* **Activation.** The 8 KiB reference is the Edgenet test boundary. The [saved Edgenet transfer](../data/payment.json) covers a different action. No mainnet feature activation, bundle delivery or live Squads execution follows from a document merge, release or offline fit.
