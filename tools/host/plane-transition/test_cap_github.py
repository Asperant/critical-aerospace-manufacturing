import importlib.machinery
import importlib.util
import stat
import types
import unittest
from pathlib import Path
from unittest import mock

loader = importlib.machinery.SourceFileLoader(
    "cap_github", str(Path(__file__).resolve().parent / "cap-github.py")
)
spec = importlib.util.spec_from_loader(loader.name, loader)
assert spec is not None
cg = importlib.util.module_from_spec(spec)
loader.exec_module(cg)


class CapGitHubTests(unittest.TestCase):
    def test_environment_uses_gh_dir(self):
        env = cg.environment("asrin", {})
        self.assertEqual(env["GH_CONFIG_DIR"], "/srv/ailab/user-profiles/asrin/gh")
        self.assertEqual(env["CAP_PROFILE"], "asrin")

    def test_credential_checks_actual_profile_uid(self):
        fake_dir_stat = types.SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=1001)
        fake_file_stat = types.SimpleNamespace(
            st_mode=stat.S_IFREG | 0o600, st_uid=1001
        )

        def fake_lstat(path):
            return fake_file_stat if str(path).endswith("hosts.yml") else fake_dir_stat

        with (
            mock.patch.object(
                cg.pwd, "getpwnam", return_value=types.SimpleNamespace(pw_uid=1001)
            ),
            mock.patch.object(Path, "lstat", fake_lstat),
            mock.patch.object(
                cg, "config_value", side_effect=["Asperant", "gho_testtoken123"]
            ),
        ):
            env, token = cg.credential("asrin")
            self.assertEqual(env["GH_CONFIG_DIR"], "/srv/ailab/user-profiles/asrin/gh")
            self.assertEqual(token, "gho_testtoken123")

    def test_credential_rejects_mismatched_uid(self):
        fake_dir_stat = types.SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=1000)
        with (
            mock.patch.object(
                cg.pwd, "getpwnam", return_value=types.SimpleNamespace(pw_uid=1001)
            ),
            mock.patch.object(Path, "lstat", return_value=fake_dir_stat),
            self.assertRaises(cg.Failure),
        ):
            cg.credential("asrin")


if __name__ == "__main__":
    unittest.main()
