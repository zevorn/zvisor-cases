# SPDX-License-Identifier: Apache-2.0

"""Check the ARM64 test profiles that the ROCK 5B bundle builder actually emits."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from build_rock5b_bundle import load_cases  # noqa: E402


class TestArm64Profiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cases = load_cases(ROOT, ROOT, ["arm64_el2", "arm64_virt"], None, set(), None)
        cls.profiles = {case["name"]: case for case in cases}

    def test_smp_uses_board_cpu_count(self):
        for suffix in ("smp", "fpu_sharing_smp"):
            case = self.profiles[f"el2.zvisor_cases.arm64.el2_runtime.{suffix}"]
            self.assertTrue(case["standalone"])
            self.assertIn("CONFIG_SMP=y", case["extra_configs"])
            self.assertFalse(any(c.startswith("CONFIG_MP_MAX_NUM_CPUS=")
                                 for c in case["extra_configs"]))
        up = self.profiles["el2.zvisor_cases.arm64.el2_runtime"]
        self.assertIn("CONFIG_SMP=n", up["extra_configs"])
        self.assertIn("CONFIG_MP_MAX_NUM_CPUS=1", up["extra_configs"])

    def test_cpu0_overlay_is_explicit(self):
        for name in ("host_cpu0_handoff", "host_service_conflict", "host_service_allowed"):
            case = self.profiles[f"zvisor_cases.arm64.{name}"]
            self.assertEqual("ZVISOR_CASE_GUEST_ON_CPU0=1" in case["extra_args"],
                             name != "host_service_allowed")
            self.assertEqual("CONFIG_ZVISOR_CASE_HOST_CONFLICT=y" in case["extra_configs"],
                             name == "host_service_conflict")

    def test_wait_policy_pair(self):
        for policy, enabled in (("trapped", "n"), ("native", "y")):
            case = self.profiles[f"zvisor_cases.arm64.guest_context_{policy}_wfi"]
            self.assertIn(f"CONFIG_ZVISOR_ARM64_NATIVE_WFI={enabled}", case["extra_configs"])
