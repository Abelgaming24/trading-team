#!/usr/bin/env python3
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from trading_team.paths import (
    cryptogamma_token_file,
    load_cryptogamma_token,
    monitor_dir,
    rdr_buckets_dir,
    rdr_dir,
    repo_root,
)


class PathConfigTests(unittest.TestCase):
    def test_defaults_are_relative_to_repo(self):
        root = repo_root()
        self.assertEqual(rdr_dir(), root / "data" / "rdr")
        self.assertEqual(rdr_buckets_dir("BTC"), root / "data" / "rdr" / "buckets")
        self.assertEqual(rdr_buckets_dir("SOL"), root / "data" / "rdr" / "buckets_sol")
        self.assertEqual(monitor_dir(), root / "monitor")
        self.assertEqual(cryptogamma_token_file(), root / "secrets" / "cryptogamma_token")
        self.assertTrue(str(rdr_dir()).startswith(str(root)))
        self.assertTrue(str(monitor_dir()).startswith(str(root)))

    def test_env_overrides(self):
        with mock.patch.dict(os.environ, {"RDR_DIR": "/tmp/custom-rdr", "MONITOR_DIR": "/tmp/custom-mon"}):
            self.assertEqual(rdr_dir(), Path("/tmp/custom-rdr"))
            self.assertEqual(monitor_dir(), Path("/tmp/custom-mon"))

    def test_token_from_env(self):
        with mock.patch.dict(os.environ, {"CRYPTOGAMMA_TOKEN": "test-token-value"}, clear=False):
            self.assertEqual(load_cryptogamma_token(), "test-token-value")

    def test_token_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            token_path = Path(tmp) / "token"
            token_path.write_text("file-token\n", encoding="utf-8")
            env = {"CRYPTOGAMMA_TOKEN_FILE": str(token_path)}
            with mock.patch.dict(os.environ, env, clear=False):
                os.environ.pop("CRYPTOGAMMA_TOKEN", None)
                self.assertEqual(load_cryptogamma_token(), "file-token")


if __name__ == "__main__":
    unittest.main()
