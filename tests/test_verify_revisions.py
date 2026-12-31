import hashlib
import io
import json
import unittest
from unittest.mock import patch
import zipfile

from scripts import verify_revisions as check


class RescanReceipts(unittest.TestCase):
    def setUp(self):
        self.rows = [{"repo": f"org/r{i}", "default_branch": "release/1", "head_sha": "a" * 40} for i in range(5)]
        self.rows[-1]["head_sha"] = None
        self.rows[-1]["default_branch"] = "not public"
        self.receipts = [
            {"repo": row["repo"], "listed_branch": "release/1" if i < 4 else "[redacted]",
             "recorded_sha": row["head_sha"], "lookup": lookup, "observed_sha": sha,
             "comparison": comparison, "observed_at": "2026-12-29T05:23:20.784+00:00"}
            for i, (row, (lookup, sha, comparison)) in enumerate(zip(self.rows, [
                ("observed", "a" * 40, "equal"), ("observed", "b" * 40, "different"),
                ("failed", None, "unknown"), ("unavailable", None, "unknown"),
                ("observed", "c" * 40, "missing_baseline"),
            ], strict=True))
        ]
        self.run = {"id": 42, "head_sha": "f" * 40, "repository": {"id": 7, "full_name": check.REPO},
                    "path": ".github/workflows/rescan.yml", "head_branch": "main", "event": "schedule",
                    "status": "completed", "conclusion": "failure", "run_started_at": "2026-12-29T05:17:00Z"}
        self.artifact = {"id": 99, "name": "rescan", "expired": False, "created_at": "2026-12-29T05:23:20Z",
                         "workflow_run": {"id": 42, "repository_id": 7, "head_sha": "f" * 40}}

    def verify(self, *, changed=False, missing=False, corrupt=False, member="revisions.json"):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            if changed:
                archive.writestr("scoreboard.json", '{"repos":[]}')
            if not missing:
                archive.writestr(member, json.dumps(self.receipts))
        digest = hashlib.sha256(data.getvalue()).hexdigest()
        metadata = {"size_in_bytes": len(data.getvalue()), "digest": "sha256:" + digest, **self.artifact}
        listing = {"total_count": 1, "artifacts": [metadata]}
        responses = {
            "actions/runs/42": json.dumps(self.run),
            "actions/runs/42/artifacts?name=rescan": json.dumps(listing),
            "actions/artifacts/99/zip": b"changed" if corrupt else data.getvalue(),
            "contents/data/scoreboard.json?ref=" + "f" * 40: json.dumps({"repos": self.rows}),
        }
        with patch.object(check, "github", side_effect=responses.__getitem__) as read:
            result = check.verify(42)
            self.assertEqual(read.call_count, 4)
            return result

    def test_original_id_is_not_current_even_under_the_same_name(self):
        self.run["repository"]["id"] = check.LEGACY_ID
        with self.assertRaises(check.InvalidReceipt):
            self.verify()

    def test_legacy_rejects_reused_repository_name(self):
        with patch.object(check, "github", return_value=json.dumps(self.run)) as read:
            with self.assertRaises(check.InvalidReceipt):
                check.verify(42, legacy=True)
            read.assert_called_once_with("actions/runs/42", legacy=True)

    def test_receipt_only_and_changed_artifacts_use_original_inventory(self):
        for changed in (False, True):
            result = self.verify(changed=changed)
            self.assertEqual(result["conclusion"], "failure")
            self.assertEqual(result["lookups"], {"observed": 3, "failed": 1, "unavailable": 1})
            self.assertEqual(result["comparisons"], {"equal": 1, "different": 1, "unknown": 2, "missing_baseline": 1})
            self.assertNotIn("org/", json.dumps(result))

    def test_manual_main_receipt(self):
        with patch.dict(self.run, event="workflow_dispatch"):
            self.assertEqual(self.verify()["lookups"]["observed"], 3)

    def test_provenance(self):
        with self.assertRaisesRegex(check.InvalidReceipt, "digest"):
            self.verify(corrupt=True)
        with self.assertRaisesRegex(check.InvalidReceipt, "revisions.json"):
            self.verify(missing=True)
        for obj, change in [(self.run, {"event": "pull_request"}), (self.run, {"head_branch": "other"}),
                            (self.artifact, {"expired": True}), (self.artifact["workflow_run"], {"id": 41}),
                            (self.artifact["workflow_run"], {"head_sha": "e" * 40})]:
            with self.subTest(change=change), patch.dict(obj, change), self.assertRaises(check.InvalidReceipt):
                self.verify()

    def test_artifact_limits_and_layout(self):
        for change in ({"size_in_bytes": check.MAX_ARCHIVE + 1}, {"digest": None}):
            with patch.dict(self.artifact, change), self.assertRaisesRegex(check.InvalidReceipt, "size or missing"):
                self.verify()
        with patch.object(check, "MAX_RECEIPT", 10), self.assertRaisesRegex(check.InvalidReceipt, "bounded"):
            self.verify()
        with self.assertRaisesRegex(check.InvalidReceipt, "exactly one"):
            self.verify(member="nested/revisions.json")
        link = zipfile.ZipInfo("revisions.json")
        link.external_attr = 0o120777 << 16
        with self.assertRaisesRegex(check.InvalidReceipt, "regular"):
            self.verify(member=link)
        self.receipts[0] = None
        with self.assertRaisesRegex(check.InvalidReceipt, "object"):
            self.verify()

    def test_rejects_incomplete_and_duplicate_receipts(self):
        self.receipts.pop()
        with self.assertRaises(check.InvalidReceipt):
            self.verify()
        self.receipts.append(self.receipts[0])
        with self.assertRaises(check.InvalidReceipt):
            self.verify()

    def test_rejects_invalid_fields(self):
        for field, value in [("repo", "org/other"), ("listed_branch", "main"), ("recorded_sha", "d" * 40),
                             ("observed_sha", None), ("observed_sha", "bad"), ("comparison", "different"),
                             ("lookup", "failed"), ("lookup", "other"), ("unexpected", True),
                             ("observed_at", "2026-12-29T05:16:59Z"), ("observed_at", "2026-12-29T05:23:21Z"),
                             ("observed_at", "2026-12-29T05:20:00"), ("observed_at", "bad")]:
            with self.subTest(field=field), patch.dict(self.receipts[0], {field: value}), self.assertRaises(ValueError):
                self.verify()
