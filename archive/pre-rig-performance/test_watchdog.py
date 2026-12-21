"""Host-only watchdog fixtures for the pre-rig endurance experiment."""

from pathlib import Path
from unittest import TestCase
from unittest.mock import patch


class WatchdogTest(TestCase):
    def test_sustained_watchdog_baseline_and_safety_limits(self):
        from reliability_pi_day2x import GIB, safety_reason

        self.assertIsNone(safety_reason(50, 0x10000, 0x10000, 3*GIB, 240_000, 240_000))
        self.assertIn("thermal", safety_reason(50, 0x10000, 0, 3*GIB, 240_000, None))
        self.assertIn("75", safety_reason(75, 0, 0, 3*GIB, 240_000, None))
        self.assertIn("GiB", safety_reason(50, 0, 0, GIB-1, 240_000, None))
        self.assertIn("RSS", safety_reason(50, 0, 0, 3*GIB, 600_000, 240_000))

    def test_watchdog_preserves_cpu_and_vm_counters_without_psi(self):
        from io import StringIO
        from reliability_pi_day2x import host_activity

        def text(path):
            if path.name == "io":
                raise FileNotFoundError("fixture has no PSI")
            return "nr_dirty 7\nnr_writeback 2\npgmajfault 11\n"

        with patch.object(Path, "open", return_value=StringIO("cpu 1 2 3 4 5 6 7 8\n")), patch.object(
            Path, "read_text", text
        ):
            self.assertEqual(host_activity(), (36, 4, 5, None, 7, 2, 11))
