from __future__ import annotations

import os
import unittest
from unittest import mock

from oh2 import config


class ModelDetectionTests(unittest.TestCase):
    def test_explicit_model_wins(self) -> None:
        choice = config.detect_model("opencode-go/big-pickle")
        self.assertEqual(choice.model, "opencode-go/big-pickle")
        self.assertEqual(choice.source, "explicit --model")

    def test_current_session_model_wins(self) -> None:
        payload = {
            "data": {
                "model": {
                    "providerID": "opencode-go",
                    "id": "muse-ember-1.1-free",
                    "variant": "default",
                }
            }
        }
        with mock.patch.dict(os.environ, {"OPENCODE_SESSION_ID": "ses_test"}, clear=False):
            with mock.patch.object(config, "_run_json", return_value=payload):
                choice = config.detect_model()
        self.assertEqual(choice.model, "opencode-go/muse-ember-1.1-free")
        self.assertIn("session", choice.source)

    def test_variant_is_preserved(self) -> None:
        payload = {
            "data": {
                "model": {
                    "providerID": "opencode-go",
                    "id": "deepseek-v4.1-flash",
                    "variant": "thinking",
                }
            }
        }
        with mock.patch.dict(os.environ, {"OPENCODE_SESSION_ID": "ses_test"}, clear=False):
            with mock.patch.object(config, "_run_json", return_value=payload):
                choice = config.detect_model()
        self.assertEqual(choice.cli_value, "opencode-go/deepseek-v4.1-flash#thinking")


if __name__ == "__main__":
    unittest.main()
