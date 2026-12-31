# A third fixed window of Token-2022 transaction shapes

This retrospective follow-up samples 100 finalized blocks from slots
486382482 through 486387485. It uses the same deterministic position rule as
the paired study and the same provider for the read-only RPC sample and the
LaserStream journal. The public manifest contains each sampled slot and the
SHA-256 of its compact derived artifact. Raw responses, transaction IDs,
accounts and signatures remain local.

| Modeled over 12 KiB / measured | Third window |
| --- | ---: |
| All non-votes | 232 / 52,875 |
| Direct Token-2022 | 153 / 1,994 |
| Four signers, first direct Token-2022 tag 8 | 132 / 132 |

The four-signer shape appeared in 10 sampled blocks. All 132 rows were
successful v0 transactions with zero resolved lookup addresses. Their modeled
wire sizes ranged from 15,762 to 15,942 bytes. None had a balance-derived
one-off signer. The observed unfunded-signer counts were 0 for 15 rows, 1 for
8 rows and 3 for 109 rows.

Subtracting one 3,734-byte ML-DSA-44 signer slot with the message fixed would
bring all 132 under 12 KiB. This is a byte-only lower bound. It does not show
that any signer is removable, that a PDA can replace one, or that a different
transaction construction is safe.

The first Token-2022 instruction's leading byte is a bounded discriminator.
It is not a full instruction parser and does not assign signer ownership to an
instruction. The sample was selected after the earlier result, so it cannot
establish a stable rate, a program regression or a causal explanation.

Run from the LaserStream harness directory. The first command reserves up to 100 RPC targets under the configured budget. The second reads only local derived files and writes a new aggregate report.

```sh
node --import tsx src/token-sample.ts --third --fetch
python3 ../../scripts/token_third_window.py \
  --input-dir out/token-third-study --output /tmp/token-third-window.json
```

Helius provided complimentary infrastructure access for this research. SolPQ
independently selected the analysis, ran the checks and interpreted the result.

## Could one busy block explain the difference?

The [three-sample comparison](fixtures/token-concentration.json) removes each
of the 100 sampled blocks in turn from both the direct transaction count and
the modeled overflow count. Each range shows the smallest and largest rate
among the 100 remaining sets of 99 blocks.

| Sample | Over 12 KiB / direct | Rate | Omit one block | Overflows in busiest five blocks | Blocks with four-signer Burn overflows |
|---|---:|---:|---:|---:|---:|
| Earlier | 36 / 1,866 | 1.93% | 1.68–1.98% | 16 | 0 |
| Later | 391 / 1,897 | 20.61% | 18.91–21.06% | 149 | 21 |
| Third | 153 / 1,994 | 7.67% | 5.43–7.90% | 102 | 10 |

Blocks are ranked by the count of modeled direct Token-2022 overflows within
each sample. In the third sample, one block contributed 48 of 153 overflows.
The ordering of the three rates survives every single-block omission.
These ranges measure sensitivity to one block only. They are not confidence
intervals. The same-provider samples use fixed positions, and the third was
chosen after examining the [earlier comparison](token-cohorts.md).
Burn refers to tag 8 on the first direct Token-2022 instruction.

Run from the repository root with the original derived samples. Both manifests
and all 300 block artifacts are checked before the aggregate report is written.

```sh
python3 -m scripts.token_concentration --paired-dir /path/to/paired \
  --third-dir /path/to/third --output /tmp/token-concentration.json
```
