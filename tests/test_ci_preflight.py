import contextlib
import io
import json
import subprocess
import unittest
from unittest.mock import patch

from scripts.ci_preflight import ALL, REPLAY, main, predict


class PredictionTests(unittest.TestCase):
    def test_visual_navigation_regression(self):
        # The site job failed on visual-flows.spec.ts in PR 340.
        self.assertIn("site", predict(["app/ReportNavigation.tsx", "tests/visual-flows.spec.ts"]))

    def test_separate_payment_and_replay(self):
        paths = ["compat/apps/snap.test.mjs", "compat/apps/lifi.test.mjs"]
        self.assertEqual(predict(paths), ("payment", "node"))
        self.assertEqual(predict(reversed(paths)), predict(paths))
        self.assertEqual(predict(["app/interop/Downstream.tsx"]), ("site", *REPLAY))

    def test_unseen_leaf_and_unknown_dependencies(self):
        self.assertEqual(predict(["tests/new-journey.spec.ts"]), ("site",))
        for paths in ([], ["pnpm-lock.yaml"], ["app/New.tsx", "lib/unseen.ts"],
                      ["compat/apps/new.test.mjs"], ["scripts/downstream.py"],
                      ["tests/a.spec.ts", "tests/a.spec.ts.bak"]):
            with self.subTest(paths=paths):
                self.assertEqual(predict(paths), ALL)

    def test_unavailable_history_only_widens_shadow(self):
        output = io.StringIO()
        with patch("sys.argv", ["preflight", "base", "--shadow"]), \
                patch("scripts.ci_preflight.git", side_effect=subprocess.TimeoutExpired("git", 10)), \
                patch("subprocess.run") as run, contextlib.redirect_stdout(output), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(), 0)
            run.assert_not_called()
        record = json.loads(output.getvalue())
        self.assertEqual(tuple(record["verify"] + record["downstream"]), ALL)

    def test_local_failure_stops_before_more_commands(self):
        outputs = [b"head", b"ref", b"base", b"unknown\0", b""]
        with patch("sys.argv", ["preflight", "base"]), \
                patch("scripts.ci_preflight.git", side_effect=outputs), \
                patch("subprocess.run") as run, contextlib.redirect_stdout(io.StringIO()):
            run.return_value.returncode = 17
            self.assertEqual(main(), 17)
            run.assert_called_once()

    def test_incomplete_local_diff_fails_even_after_base_resolution(self):
        outputs = [b"head", b"ref", b"base", b"", OSError("listing failed")]
        with patch("sys.argv", ["preflight", "base"]), \
                patch("scripts.ci_preflight.git", side_effect=outputs), \
                patch("subprocess.run") as run, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(), 2)
            run.assert_not_called()
