import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load_module(name, rel_path):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class GuardAndAdapterTests(unittest.TestCase):
    def test_git_commit_guard_blocks_bypasses_and_allows_echo(self):
        guard = load_module("git_commit_guard", "hooks/git_commit_guard.py")
        must_block = [
            "git commit -m x",
            "git -C /tmp commit -m x",
            "git -C/tmp commit -m x",
            'powershell -Command "git commit -m x"',
            'pwsh -Command "git commit -m x"',
            r"C:\Program Files\Git\cmd\git.exe commit -m x",
            'python -c "import subprocess; subprocess.run([\'git\',\'commit\'])"',
            "git -c alias.ci=commit ci -m x",
        ]
        must_allow = [
            "git status",
            "git commit-graph write",
            "git log --grep=commit",
            "echo git commit -m x",
        ]
        for cmd in must_block:
            with self.subTest(block=cmd):
                self.assertTrue(guard.inspect_command(cmd))
        for cmd in must_allow:
            with self.subTest(allow=cmd):
                self.assertFalse(guard.inspect_command(cmd))

    def test_git_commit_guard_empty_stdin_fails_closed(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "hooks/git_commit_guard.py")],
            input="",
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertNotEqual(json.loads(proc.stdout).get("decision"), "allow")

    def test_code_search_guard_blocks_windows_tools_and_allows_benign_text(self):
        guard = load_module("code_search_guard", "hooks/code_search_guard.py")
        self.assertEqual(guard.check_grep_search({"SearchPath": "", "Includes": ["*.json"]})["decision"], "deny")
        for cmd in ("Select-String -Path src/app.py -Pattern foo", "sls foo src/app.py", "findstr /s foo *.py", "rg foo src/app.py"):
            with self.subTest(deny=cmd):
                self.assertEqual(guard.check_run_command({"CommandLine": cmd})["decision"], "deny")
        for cmd in ("git commit -m 'fix grep bug'", "echo 'using rg for search'", "echo foo | grep foo", "rg foo README.md", "rg -g '*.md' foo docs/"):
            with self.subTest(allow=cmd):
                self.assertEqual(guard.check_run_command({"CommandLine": cmd})["decision"], "allow")

    def test_bflow_hook_detection_and_bare_preplan_reset(self):
        hook = load_module("bflow_hook", "runtime/bflow_hook.py")
        self.assertIsNone(hook.detect_hook("b-preplan is not working, why?"))
        self.assertEqual(hook.detect_hook("b-preplan"), "b-preplan")
        self.assertEqual(hook.detect_hook("/b-plan-review now"), "b-plan-review")
        self.assertEqual(hook.detect_hook("b-flow status"), "__status__")
        self.assertIsNone(hook.FRONTEND_SIGNAL.search("b-implement pagination page size bug"))
        with tempfile.TemporaryDirectory() as ws:
            hook.activate("b-plan", ws)
            hook.activate("b-preplan", ws)
            self.assertEqual(hook.load_state(ws)["completedSteps"], [])

    def test_adapters_deny_on_mocked_secret_leak(self):
        with tempfile.TemporaryDirectory() as ws:
            env = dict(os.environ, BETTERLEAKS_TEST_MODE="1", BETTERLEAKS_MOCK_FINDINGS="FAKE_TOKEN")
            agy = subprocess.run(
                [sys.executable, str(ROOT / "adapters/antigravity.py")],
                input=json.dumps({"workspace": ws, "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m x"}}}),
                text=True, capture_output=True, env=env, check=True,
            )
            cdx = subprocess.run(
                [sys.executable, str(ROOT / "adapters/codex.py")],
                input=json.dumps({"hook_event_name": "PreToolUse", "cwd": ws, "tool_input": {"command": "git commit -m x"}}),
                text=True, capture_output=True, env=env, check=True,
            )
            self.assertEqual(json.loads(agy.stdout)["decision"], "deny")
            self.assertEqual(json.loads(cdx.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_integrations_jsonc_and_missing_opencode(self):
        ig = load_module("integrations", "integrations.py")
        with mock.patch.object(ig.shutil, "which", return_value=None):
            self.assertIsNone(ig.opencode_major())
        fake_proc = mock.Mock(stdout="opencode v2.4.6\n")
        with mock.patch.object(ig.shutil, "which", return_value="opencode"), \
                mock.patch.object(ig.subprocess, "run", return_value=fake_proc):
            self.assertEqual(ig.opencode_major(), 2)
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "opencode.jsonc").write_text('{\n  // comment\n  "mcp": {\n    "custom": {"type": "local", "command": ["x"],},\n  },\n}\n', encoding="utf-8")
            with mock.patch.object(ig, "opencode_major", return_value=None):
                res = ig.configure_opencode(root, None)
            self.assertTrue(any("context7" in line and "registered" in line for line in res))

    def test_install_tool_setup_notes_suggests_missing_tools(self):
        inst = load_module("install", "install.py")
        with mock.patch.object(inst.shutil, "which", return_value=None):
            notes = inst.tool_setup_notes(["codex"])
        joined = "\n".join(notes).lower()
        self.assertIn("codex cli", joined)
        self.assertIn("ffmpeg", joined)
        self.assertIn("playwright", joined)


if __name__ == "__main__":
    unittest.main()
