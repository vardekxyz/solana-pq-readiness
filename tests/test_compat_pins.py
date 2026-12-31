import json
import unittest
from pathlib import Path

from compat.c import probe
from verification import runtime


CASES = json.loads((Path(__file__).parent / "fixtures/compat-pins.json").read_text())
PINS = json.loads((probe.HERE / "pins.json").read_text())


class CompatPinsTests(unittest.TestCase):
    def test_build_order_and_pins_match_saved_results(self):
        sources, parsers = probe.parser_pins(dict(reversed(PINS.items())))
        self.assertEqual([p[0] for p in parsers], ["firedancer", "harmonic-samba", "firebam", "ledger"])
        self.assertEqual(sources["ledger-sdk"][:2], ("LedgerHQ/ledger-secure-sdk", PINS["ledger-sdk"]["commit"]))
        for binary, package, version in parsers:
            repo, commit, _ = sources["app-solana" if binary == "ledger" else binary]
            self.assertEqual(commit, PINS[binary]["commit"])
            evidence = runtime.measurements()[repo.lower()]
            self.assertEqual((package, version), (evidence["package"], evidence["version"]))

    def test_invalid_sources_fail_before_fetch(self):
        for binary in PINS:
            with self.assertRaises(ValueError):
                probe.parser_pins({k: v for k, v in PINS.items() if k != binary})
            for commit in [*CASES["badCommits"], CASES["differentCommit"]]:
                with self.assertRaises(ValueError):
                    probe.parser_pins({**PINS, binary: {**PINS[binary], "commit": commit}})
        for patch in CASES["badParsers"]:
            with self.assertRaises(ValueError):
                probe.parser_pins({**PINS, "firedancer": {**PINS["firedancer"], **patch}})

    def test_override_pins(self):
        for kind, rows in (("untested", runtime.UNSCORED), ("kib12-caps", runtime.KIB12_CAPS)):
            repo, row = next(iter(rows.items()))
            for patch in [{"commit": c} for c in CASES["badCommits"]] + (
                CASES["badUntested"] if kind == "untested" else [{"why": ""}]
            ):
                with self.assertRaises(ValueError):
                    runtime.validate_overrides({repo: {**row, **patch}}, kind)
            with self.assertRaises(ValueError):
                runtime.validate_overrides({repo: row, repo.upper(): row}, kind)
            for name, entry in rows.items():
                for head in (entry["commit"], "", "0" * 40):
                    matched = (runtime.kib12_capped(name.upper(), head) if kind == "kib12-caps"
                               else "untested_reason" in runtime.runtime_fields(name.upper(), head))
                    self.assertEqual(matched, head == entry["commit"], name)
