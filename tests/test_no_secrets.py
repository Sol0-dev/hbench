from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP = {".git", "__pycache__", ".venv", "runs", "node_modules"}
PATTERNS = (
    re.compile(r"ar_[A-Za-z0-9]{10,}"),
    re.compile(r"sk-[A-Za-z0-9]{10,}"),
    re.compile(r"gho_[A-Za-z0-9]{10,}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"apiKey\s*[:=]\s*[\"'][A-Za-z0-9_-]{20,}[\"']"),
)


class NoSecretsTests(unittest.TestCase):
    def test_no_api_keys_are_tracked(self) -> None:
        hits: list[str] = []
        for path in ROOT.rglob("*"):
            if not path.is_file() or any(part in SKIP for part in path.parts):
                continue
            if path.suffix.lower() not in (".py", ".md", ".json", ".toml", ".txt", ".yaml", ".yml", ".sh"):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for pattern in PATTERNS:
                if pattern.search(text):
                    hits.append(str(path.relative_to(ROOT)))
                    break
        self.assertEqual(hits, [], "potential secrets found in: " + ", ".join(sorted(set(hits))))


if __name__ == "__main__":
    unittest.main()
