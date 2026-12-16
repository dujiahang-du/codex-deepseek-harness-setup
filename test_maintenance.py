import json
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path

import install


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.exe = self.root / "DeepSeek Harness.exe"
        self.worker = self.root / "skills/deepseek-harness-worker"
        self.restore()

    def plan(self):
        return install.worker_plan(install.WORKER_SOURCE, self.root, self.exe)

    def restore(self):
        install.restore_worker(self.plan(), self.exe, "auto")

    def insights_profile(self, name, declared, actual):
        # 构建临时 Desktop profile，写入 dsh-context 声明版本与实装 package.json。
        profile = self.root / "profiles" / name
        package = profile / "node_modules" / install.INSIGHTS / "package.json"
        package.parent.mkdir(parents=True)
        manifest = {
            "dsh": {"profile": {"bundles": list(install.WEB_BUNDLES)}},
            "dependencies": {install.INSIGHTS: declared},
        }
        (profile / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
        package.write_text(json.dumps({"version": actual}), encoding="utf-8")
        return profile

    def test_repeat_and_relocate(self):
        self.restore()
        self.exe = self.root / "new/DeepSeek Harness.exe"
        self.restore()
        self.assertEqual(self.plan()[2], self.plan()[3])
        self.assertEqual(json.loads(self.plan()[4])["harness_exe"], self.exe.as_posix())

    def test_published_worker_upgrade(self):
        script = self.worker / "scripts/run_worker.py"
        for revision in ("9f2c8a4", "8210d19"):
            with self.subTest(revision=revision):
                source = "skills/deepseek-harness-worker/scripts/run_worker.py"
                old = subprocess.run(["git", "show", f"{revision}:{source}"], capture_output=True)
                if old.returncode:
                    self.skipTest("Requires checkout with release history")
                script.write_bytes(old.stdout)
                self.restore()
                self.assertEqual(script.read_bytes(), (install.HERE / source).read_bytes())

    def test_custom_worker_preserved(self):
        path = self.worker / "SKILL.md"
        path.write_bytes(b"custom")
        with self.assertRaisesRegex(ValueError, "modified: SKILL.md"):
            self.restore()
        self.assertEqual(path.read_bytes(), b"custom")

    def test_tool_failure_is_visible(self):
        worker = runpy.run_path(str(self.worker / "scripts/run_worker.py"))
        events = [
            dict(type="session", sessionId="test"),
            dict(type="tool_call", callId="1", tool="read"),
            dict(type="tool_result", callId="1", status="error"),
            dict(type="final", sessionId="test", reason={"kind": "completed"}, text="done"),
        ]
        result = worker["summarize"]("\n".join(map(json.dumps, events)), 0)
        self.assertEqual(result["unsuccessful_tools"], ["read"])
        self.assertEqual(result["verification"], "requires_review")

    def test_versions_match(self):
        worker = runpy.run_path(str(self.worker / "scripts/run_worker.py"))
        self.assertEqual(worker["VERSIONS"], install.VERSIONS)

    def test_desktop_insights_supported_versions_reuse(self):
        # 声明与实装版本一致且属于支持范围时，应判定为复用（无需安装）。
        for version in ("0.86.0", "0.95.3"):
            with self.subTest(version=version):
                profile = self.insights_profile(f"supported-{version}", version, version)
                self.assertFalse(install.desktop_insights_plan(profile))

    def test_desktop_insights_mismatch_or_unknown_rejected(self):
        # 声明与实装版本不一致或出现未知版本时，应拒绝并保留现有插件。
        cases = (
            ("mismatch-86-95", "0.86.0", "0.95.3"),
            ("mismatch-95-86", "0.95.3", "0.86.0"),
            ("unknown-both", "0.99.0", "0.99.0"),
            ("unknown-declared", "0.99.0", "0.86.0"),
            ("unknown-actual", "0.95.3", "0.99.0"),
        )
        for name, declared, actual in cases:
            with self.subTest(name=name):
                profile = self.insights_profile(name, declared, actual)
                with self.assertRaises(ValueError):
                    install.desktop_insights_plan(profile)
