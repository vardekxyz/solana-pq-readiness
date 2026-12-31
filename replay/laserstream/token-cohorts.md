# Which transactions crossed 12 KiB in two Token-2022 samples?

In the later sample, **311 of 391** over-limit transactions with a direct Token-2022 call had four signers and Burn as their first Token-2022 instruction. The earlier sample had no transactions with that combination. Four modeled ML-DSA-44 signer slots alone occupy 14,936 bytes. The classification describes the whole transaction and does not establish which instruction required a signer.

| Over 12,288 bytes / measured transactions | Earlier | Later |
|---|---:|---:|
| All non-votes | 102 / 41,251 | 428 / 42,108 |
| Direct Token-2022 | 36 / 1,866 | 391 / 1,897 |
| Four signers, first direct Token-2022 tag 8 | 0 / 0 | 311 / 311 |
| Remaining direct Token-2022 | 36 / 1,866 | 80 / 1,586 |
| Direct Token-2022 and another tracked program | 0 / 1,346 | 18 / 858 |
| No direct Token-2022 | 66 / 39,385 | 37 / 40,211 |
| Pump.fun without direct Token-2022 | 0 / 6,777 | 9 / 5,812 |

Rows overlap. An empty denominator means the shape was absent. The [Token-2022 interface](https://docs.rs/spl-token-2022-interface/latest/src/spl_token_2022_interface/instruction.rs.html) assigns tag 8 to Burn. We classify by the leading byte of the first top-level call to that program. This does not inspect inner instructions or prove an individual operation completed. Both execution successes and failures count. Direct invocations of each tracked program count once per transaction.

## Compare like transactions

The unadjusted direct-call rates were 1.93% and 20.61%. Matching on exact signer count, wire version and execution outcome yielded 2.52% and 2.00% with matched weight 1,189 per side. Adding the first Token-2022 instruction's position and tag yielded 3.03% on each side with weight 759. Each retained stratum needed at least ten transactions per side. We weighted both rates by the smaller of the two counts in that stratum.

The detailed comparison represents only about 40% of each sample by weight. It excludes the newly frequent four-signer Burn group. It cannot rule out changes among unmatched transactions or isolate program behavior from differences in accounts, lookup tables, message length or traffic composition. The two periods were selected after observing elevated overflow rates. No network-wide rate or program regression follows from them.

## Reproduce the sample

The December 26, 2026 UTC windows cover 5,000 observed blocks each, from slot 486352458 through 486357457 and 486377474 through 486382481. For zero-based group i from 0 to 99, take one slot from each group of 50 observed blocks in ascending order. The offset is the first eight hex digits of SHA-256 of the UTF-8 string `solpq-v1:<i>`, interpreted as an integer modulo 50. Both periods use the same offsets.

The [frozen manifest](fixtures/token-slots.json) pins each sampled slot and the SHA-256 of its compact derived JSON, including block hash and ordered rows. On the original run, all 200 finalized Helius RPC blocks matched the Helius LaserStream journal's measured and overflow counts, both overall and for direct Token-2022. Both services share a provider. Subsequent runs check the manifest and require every block.

From this directory with the existing local RPC budget and dependencies configured, the first command reserves up to 200 RPC targets. The second runs offline. Keep the per-block inputs local and use a new output filename.

```sh
node --import tsx src/token-sample.ts --fetch
python3 ../../scripts/token_cohorts.py --input-dir out/token-study --output out/token-results.json
```

Helius provided complimentary infrastructure access for this research. SolPQ independently selected the samples, ran the analysis and interpreted the results.
