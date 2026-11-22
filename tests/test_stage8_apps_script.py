"""Execute the Stage 8 Apps Script fingerprint contract in Node.js."""

from pathlib import Path
import shutil
import subprocess
import unittest


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class Stage8AppsScriptTests(unittest.TestCase):
    def test_fingerprint_bind_resolve_and_uniqueness(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is unavailable")
        completed = subprocess.run(
            [node, str(PROJECT_ROOT / "tests" / "test_stage8_apps_script.js")],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(
            0,
            completed.returncode,
            msg=f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}",
        )
        self.assertIn(
            "APPS_SCRIPT_STAGE9_FINGERPRINT_ACCESS_TESTS_OK",
            completed.stdout,
        )


if __name__ == "__main__":
    unittest.main()
