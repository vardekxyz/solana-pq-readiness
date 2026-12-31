import json
import unittest
from pathlib import Path

from scripts import migration, migration_envelope


ROOT = Path(__file__).resolve().parents[1]
SAVED = json.loads((ROOT / "data/migration-envelope.json").read_text())


class MigrationEnvelopeTests(unittest.TestCase):
    def test_saved_envelope_matches_frozen_inputs(self):
        self.assertEqual(migration_envelope.build(), SAVED)

    def test_registration_shapes_preserve_the_existing_registration_cost(self):
        unique = SAVED["models"]["unique_payer"]["shape"]
        sponsor = SAVED["models"]["shared_sponsor"]["shape"]
        self.assertEqual(unique["requested_compute_units"], migration.REGISTER_CU)
        self.assertEqual(unique["entry_bytes"], migration.REGISTER_BYTES + migration_envelope.ENTRY_OVERHEAD)
        self.assertEqual(sponsor["requested_compute_units"], migration.REGISTER_CU + migration.SIGNATURE_CU + migration.WRITE_LOCK_CU)
        self.assertEqual(sponsor["entry_bytes"], migration.REGISTER_BYTES + 64 + 32 + migration_envelope.ENTRY_OVERHEAD)
        self.assertEqual(sponsor["shared_account_compute_units"], sponsor["requested_compute_units"])

    def test_shared_sponsor_is_limited_by_the_per_account_compute_limit(self):
        limits = SAVED["limits"]
        sponsor = SAVED["models"]["shared_sponsor"]
        self.assertEqual(sponsor["dedicated_quota_registrations"]["50"], limits["account_compute_units"] // sponsor["shape"]["requested_compute_units"])

    def test_residual_bounds_never_exceed_the_reserved_quota(self):
        for model in SAVED["models"].values():
            for share, values in model["after_requested_aggregate_registrations"].items():
                self.assertLessEqual(values["0"], values["50"])
                self.assertLessEqual(values["50"], values["100"])
                self.assertLessEqual(values["100"], model["dedicated_quota_registrations"][share])

    def test_account_rows_require_the_same_ordered_transaction_identities(self):
        expected = [(101, 0), (102, 1)]
        with self.assertRaisesRegex(ValueError, "account rows"):
            migration_envelope.require_matching_account_rows(list(reversed(expected)), expected)


if __name__ == "__main__":
    unittest.main()
