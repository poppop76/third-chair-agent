# -*- coding: utf-8 -*-
"""密钥保管测试。

这些用例守的是一条很实际的要求：密钥不能明文躺在磁盘上。
"""

from __future__ import annotations
import sys

import os
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tc.infra import keyring


class TestKeyring(unittest.TestCase):
    """密钥保管：存取往返、磁盘上不是明文、不同服务不串。"""

    def setUp(self):
        # 临时目录放在工作区内：系统 %TEMP% 在受限环境下不可写。
        import shutil
        import uuid
        root = Path(__file__).resolve().parent.parent / ".tmp_tests"
        root.mkdir(parents=True, exist_ok=True)
        self.tmp = root / f"keyring-{uuid.uuid4().hex[:10]}"
        self.tmp.mkdir(parents=True, exist_ok=True)
        self._root = root

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_store_and_load_roundtrip(self):
        if not keyring.IS_WINDOWS:
            self.skipTest("需要 DPAPI")
        keyring.store_key(self.tmp, "minimax", "TESTKEY-12345", quiet=True)
        self.assertEqual(keyring.load_key(self.tmp, "minimax"), "TESTKEY-12345")

    def test_stored_file_is_not_plaintext(self):
        """磁盘上的文件里不能出现明文密钥。"""
        if not keyring.IS_WINDOWS:
            self.skipTest("需要 DPAPI")
        secret = "TESTKEY-plaintext-canary-xyz"
        p = keyring.store_key(self.tmp, "minimax", secret, quiet=True)
        raw = p.read_bytes()
        self.assertNotIn(secret.encode("utf-8"), raw)
        self.assertNotIn(b"TESTKEY", raw)

    def test_different_service_does_not_match(self):
        if not keyring.IS_WINDOWS:
            self.skipTest("需要 DPAPI")
        keyring.store_key(self.tmp, "minimax", "TESTKEY-a", quiet=True)
        self.assertIsNone(keyring.load_key(self.tmp, "deepseek"))

    def test_empty_secret_rejected(self):
        if not keyring.IS_WINDOWS:
            self.skipTest("需要 DPAPI")
        with self.assertRaises(ValueError):
            keyring.store_key(self.tmp, "minimax", "   ")

    def test_env_var_used_when_keyring_absent(self):
        os.environ["TC_TEST_KEY_X"] = "TESTKEY-from-env"
        try:
            got = keyring.resolve_key(self.tmp, "nobody", "TC_TEST_KEY_X")
            self.assertEqual(got, "TESTKEY-from-env")
        finally:
            del os.environ["TC_TEST_KEY_X"]

    def test_keyring_takes_priority_over_env(self):
        if not keyring.IS_WINDOWS:
            self.skipTest("需要 DPAPI")
        os.environ["TC_TEST_KEY_Y"] = "TESTKEY-from-env"
        try:
            keyring.store_key(self.tmp, "svc", "TESTKEY-from-keyring", quiet=True)
            got = keyring.resolve_key(self.tmp, "svc", "TC_TEST_KEY_Y")
            self.assertEqual(got, "TESTKEY-from-keyring")
        finally:
            del os.environ["TC_TEST_KEY_Y"]

    def test_scrub_removes_plaintext_from_env_file(self):
        env = self.tmp / ".env"
        env.write_text("A=1\nTC_REMOTE_API_KEY=TESTKEY-plaintext\nB=2\n",
                       encoding="utf-8")
        changed = keyring.scrub_plaintext(self.tmp, "TC_REMOTE_API_KEY")
        self.assertTrue(changed)
        text = env.read_text(encoding="utf-8")
        self.assertNotIn("TESTKEY-plaintext", text)
        self.assertIn("A=1", text)
        self.assertIn("B=2", text)


class TestNoPlaintextKeyInRepo(unittest.TestCase):
    """仓库里不能出现明文密钥。"""

    def test_no_key_like_strings_in_source(self):
        import re
        from pathlib import Path
        import tc
        root = Path(tc.__file__).parent
        pat = re.compile(r"sk-[A-Za-z0-9_\-]{20,}")
        offenders = []
        for p in root.rglob("*.py"):
            for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if pat.search(line):
                    offenders.append(f"{p.name}:{i}")
        self.assertEqual(offenders, [], f"源码里有疑似密钥：{offenders}")


if __name__ == "__main__":
    unittest.main()
