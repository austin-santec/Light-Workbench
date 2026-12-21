"""Exercise the real PowerShell updater only in disposable Windows directories."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(os.name == "nt" and shutil.which("powershell.exe"),
                     "Windows PowerShell integration requires Windows")
class WindowsUpdaterTests(unittest.TestCase):
    def test_transaction_archive_and_shortcut_scenarios(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="lwb updater's tests ") as directory:
            report_path = Path(directory) / "results.json"
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                 str(root / "tests/updater_cases.ps1"), "-Workspace", directory,
                 "-ReportPath", str(report_path)],
                cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=150,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            report = json.loads(report_path.read_text(encoding="utf-8-sig"))
            self.assertEqual(report["count"], 25)
            self.assertEqual(len(set(report["passed"])), report["count"])


if __name__ == "__main__":
    unittest.main()
