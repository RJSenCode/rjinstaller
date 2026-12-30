import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rjinstaller import github  # noqa: E402
from rjinstaller.common import RJError, format_env_value, read_env, valid_name  # noqa: E402


class ManifestTests(unittest.TestCase):
    def test_valid(self):
        m = github.parse_manifest('{"name":"todo","version":"1.0","entrypoint":"backend/app.py"}')
        self.assertEqual(m["default_port"], 8080)

    def test_path_traversal_rejected(self):
        with self.assertRaises(RJError):
            github.parse_manifest('{"name":"todo","version":"1","entrypoint":"../x.py"}')

    def test_bad_name_rejected(self):
        for bad in ("../etc", "Todo", "rjinstaller", ""):
            self.assertFalse(valid_name(bad))


class EnvTests(unittest.TestCase):
    def test_roundtrip(self):
        import tempfile
        v = 'a b "q" \\ #x'
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as f:
            f.write(f"K={format_env_value(v)}\n")
        self.assertEqual(read_env(Path(f.name))["K"], v)


if __name__ == "__main__":
    unittest.main()
