"""Exercise the public generator and the V3R2 build ordering offline."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


BUILD = Path(__file__).resolve().parents[1] / "generator/build.py"


class V3R2BuildTest(unittest.TestCase):
    def test_suite_and_driver(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "source"
            cmd = [sys.executable, "-B", str(BUILD), "--target", "v3r2",
                   "--library", "OVOFFICE", "--jobq", "QGPL/QBATCH", "--output", str(output)]
            subprocess.run(cmd, check=True, capture_output=True)
            report = json.loads((output / "V3R2-REPORT.json").read_text())
            self.assertEqual(report["blockers"], [])
            self.assertEqual(len(report["members"]), 80)
            self.assertFalse((output / "BLDOFF.CLLE").exists())
            self.assertFalse((output / "OVSETP.DDS").exists())
            self.assertIn("JOBQ(QGPL/QBATCH)", (output / "OVRCTL.CLLE").read_text())
            lines = (output / "OVF64BLD.CLP").read_text().splitlines()
            self.assertLessEqual(max(map(len, lines)), 80)
            driver = " ".join(" ".join(lines).replace("+", "").split())
            self.assertLess(driver.index("CRTBNDC PGM(OVOFFICE/OVSHT64)"),
                            driver.index("CRTBNDRPG PGM(OVOFFICE/OVSHEET)"))
            self.assertIn("SRCMBR(OVSHP64)", driver)
            self.assertIn("WAITRCD(1) DFRWRT(*NO)", driver)
            refusal = subprocess.run(cmd, capture_output=True, text=True)
            self.assertNotEqual(refusal.returncode, 0)
            self.assertIn("output already exists", refusal.stderr)
