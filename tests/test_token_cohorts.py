import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("token_cohorts", ROOT / "scripts/token_cohorts.py")
cohorts = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cohorts)


def row(slot, token=True, over=False, signers=1, tag=1, succeeded=True):
    programs = ["Token-2022"] if token else ["Pump.fun"]
    return {
        "signers": signers,
        "version": 0,
        "oneOffSigners": 0,
        "unfundedSigners": 0,
        "messageBytes": 100,
        "altAddressesInlined": 0,
        "succeeded": succeeded,
        "programs": programs,
        "tags": [[0, tag]] if token else [],
        "bytes": 13000 if over else 1000,
    }


class TokenCohortsTests(unittest.TestCase):
    def make_input(self, mutate=None):
        directory = tempfile.TemporaryDirectory()
        path = Path(directory.name)
        early = list(range(cohorts.EARLY[0], cohorts.EARLY[0] + 100))
        late = list(range(cohorts.LATE[0], cohorts.LATE[0] + 100))
        slots = early + late
        (path / "slots.json").write_text(json.dumps(slots))
        for i, slot in enumerate(slots):
            payload = {"slot": slot, "hash": f"hash-{slot}", "rows": [row(slot, over=i % 2 == 0)] * 10}
            if mutate and slot == slots[-1]:
                mutate(payload)
            (path / f"{slot}.json").write_text(json.dumps(payload))
        return directory, path

    def test_changed_frozen_rows_are_rejected(self):
        directory, path = self.make_input()
        self.addCleanup(directory.cleanup)
        slots = json.loads((path / "slots.json").read_text())
        with self.assertRaisesRegex(ValueError, "changed sample"):
            cohorts.study(path, dict.fromkeys(slots, "0" * 64))

    def test_only_first_direct_instruction_classifies_burn(self):
        burn = row(0, tag=8, signers=4, over=True)
        other = row(0, tag=12, signers=4, over=True)
        other["tags"].append([1, 8])
        counts = cohorts.counts([burn, other])
        self.assertEqual(counts["direct_token_first_burn_four_signers"]["count"], 1)
        self.assertEqual(counts["direct_token_other_shapes"]["count"], 1)

    def test_builds_pooled_matched_rates_and_overlap(self):
        directory, path = self.make_input()
        self.addCleanup(directory.cleanup)
        report = cohorts.study(path)
        direct = report["windows"]["early"]["rows"]["direct_token"]
        self.assertEqual(direct["count"], 1000)
        self.assertEqual(direct["over12288"], 500)
        matched = report["matchedDirectToken"]["signerVersionOutcome"]
        self.assertEqual(matched["matched_mass"], 1000)
        self.assertEqual(len(matched["cells"]), 1)

    def test_rejects_token_tag_without_direct_program(self):
        directory, path = self.make_input(lambda payload: payload["rows"][0].update(programs=["Pump.fun"]))
        self.addCleanup(directory.cleanup)
        with self.assertRaisesRegex(ValueError, "tag without"):
            cohorts.study(path)

    def test_rejects_missing_block_hash(self):
        directory, path = self.make_input(lambda payload: payload.update(hash=""))
        self.addCleanup(directory.cleanup)
        with self.assertRaisesRegex(ValueError, "block hash"):
            cohorts.study(path)

    def test_rejects_duplicate_block_hash(self):
        directory, path = self.make_input(lambda payload: payload.update(hash="hash-486352458"))
        self.addCleanup(directory.cleanup)
        with self.assertRaisesRegex(ValueError, "duplicate block hash"):
            cohorts.study(path)


if __name__ == "__main__":
    unittest.main()
