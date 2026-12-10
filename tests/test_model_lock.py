from __future__ import annotations

import unittest

from oh2 import config


class ModelLockTests(unittest.TestCase):
    def test_model_is_locked(self) -> None:
        self.assertEqual(config.LOCKED_MODEL, "opencode-go/deepseek-v4.1-flash")
        self.assertEqual(config.detect_model().model, config.LOCKED_MODEL)
        self.assertEqual(config.detect_model("other/provider").model, config.LOCKED_MODEL)


if __name__ == "__main__":
    unittest.main()
