import unittest


class VersionTests(unittest.TestCase):
    def test_version(self):
        import runpilot
        self.assertEqual(runpilot.__version__, "0.1.0")
        self.assertEqual(runpilot.PROTOCOL, 1)


if __name__ == "__main__":
    unittest.main()
