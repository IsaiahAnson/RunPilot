"""Getting a lab profile ready for a scenario, and what a result set says about the build it tested."""

import unittest
from unittest import mock

from runpilot import profiles, scenario
from tests.test_scenario import ONE_PHASE, ScenarioTestCase


class ExistingProfileTests(ScenarioTestCase):
    def test_the_launch_alone_checks_an_existing_profile(self):
        """preflight verifies it after the toggles, which is the state that boots. The check before them read every
        file once more."""
        self.existing = ["demo"]
        with mock.patch.object(profiles, "verify", mock.Mock(side_effect=AssertionError("the launch does that"))):
            rs = scenario.run(self.P, self.load(ONE_PHASE))
        self.assertEqual([v["error"] for v in rs["variants"]], [None, None])
        self.assertEqual(len(self.launches), 2)


if __name__ == "__main__":
    unittest.main()
