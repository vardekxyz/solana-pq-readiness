# Static site inputs, version 1

Use a reviewed checkout with Python 3.11 or newer and Git. Choose a full commit
ID from the public repository. The output directory must be new.

```sh
revision=$(git rev-parse HEAD)
python3 scripts/web_export.py export "$revision" ../web-v1
python3 scripts/web_export.py verify "$revision" ../web-v1
python3 -m unittest tests.test_web_export
```

The exporter reads regular Git blobs listed in `scripts/web_inputs_v1.txt`.
The checkout supplies the exporter and its allowlist. The specified commit
supplies the content. Record both revisions if they differ. Verification
requires the source commit locally and checks every file against Git as
well as the manifest. Review all changes to the allowlist. Newly introduced
inputs require an explicit entry. Never execute an export from an untrusted
source. It includes the shared replay model and payment source for reproducibility.

The UTF-8 `manifest.json` contains integer `schemaVersion` 1, the full
`revision`, a `files` object keyed by repository-relative path with integer
`bytes` and lowercase hex `sha256`, and an `indexes` object. Each of
`scoreboard` and `constellation` records its own UTC `generated_at` and
`total_repos`. These are observation times, independent of the export clock.
The index checks cover row identity, revision, score, check shape and PQ
runtime status. They do not recompute results. Preserve evidence, absent
fields, held rows and untested states. Run the existing snapshot verification
before accepting updated research. Breaking changes require a new version.

The bundle is a build input. Keep it outside the served directory. The
existing routes still strip PR metadata, enrich the PQ feed, and generate
reports and badges. The public scanner, issue form, rescoring workflows,
research tools, saved fixtures and proofs remain in this repository.
