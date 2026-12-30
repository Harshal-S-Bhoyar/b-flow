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
            'node -e "require(\'child_process\').execSync(\'git commit -m x\')"',
            'pwsh -Command "iex \'git commit -m x\'"',
            'iex "git commit -m x"',
            "xargs git commit",
            "find . -exec git commit {} +",
            "git -c alias.ci=commit ci -m x",
        ]
        must_allow = [
            "git status",
            "git commit-graph write",
            "git log --grep=commit",
            "echo git commit -m x",
            "echo '$(git commit)'",
        ]
        for cmd in must_block:
            with self.subTest(block=cmd):
                self.assertTrue(guard.inspect_command(cmd))
        for cmd in must_allow:
            with self.subTest(allow=cmd):
                self.assertFalse(guard.inspect_command(cmd))
        self.assertTrue(guard.extract_git_dir("git -C other_repo commit -m x", "/ws").endswith("other_repo"))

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
        self.assertEqual(guard.check_grep_search({"SearchPath": "docs", "Includes": ["*.py*"]})["decision"], "deny")
        self.assertEqual(guard.check_grep_search({"SearchPath": "docs", "Includes": ["*"]})["decision"], "deny")
        for cmd in (
            "Select-String -Path src/app.py -Pattern foo",
            "sls foo src/app.py",
            "findstr /s foo *.py",
            "rg foo src/app.py",
            "git grep foo",
            "rg -g '*.py' foo docs/",
            "env rg foo src/",
            "command grep foo .",
            "bash -c 'grep foo src/'",
        ):
            with self.subTest(deny=cmd):
                self.assertEqual(guard.check_run_command({"CommandLine": cmd})["decision"], "deny")
        self.assertEqual(guard.check_run_command({"command": "rg foo src/"})["decision"], "deny")
        for cmd in (
            "git commit -m 'fix grep bug'",
            "echo 'using rg for search'",
            'echo "a; grep b"',
            "@'\nag = [1, 2]\n'@ | python -",
            "echo foo | grep foo",
            "rg foo README.md",
            "rg -g '*.md' foo docs/",
        ):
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
        cdx_empty = subprocess.run(
            [sys.executable, str(ROOT / "adapters/codex.py")],
            input="", text=True, capture_output=True, check=True,
        )
        self.assertEqual(json.loads(cdx_empty.stdout)["hookSpecificOutput"]["permissionDecision"], "ask")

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
        with mock.patch.object(inst, "_find_tool", return_value=None), \
                mock.patch.object(inst.shutil, "which", return_value=None):
            notes = inst.tool_setup_notes(["codex"])
        joined = "\n".join(notes).lower()
        self.assertIn("codex cli", joined)
        self.assertIn("jq", joined)
        self.assertIn("ffmpeg", joined)
        self.assertIn("playwright", joined)

    def test_bom_json_and_opencode_agent_bullet_in_description(self):
        inst = load_module("install", "install.py")
        ig = load_module("integrations", "integrations.py")
        with tempfile.TemporaryDirectory() as raw:
            td = Path(raw)
            bom_json = td / "bom.json"
            bom_json.write_bytes(b"\xef\xbb\xbf" + b'{"ok": true}')
            self.assertEqual(inst.read_json(bom_json), {"ok": True})
            bom_jsonc = td / "bom.jsonc"
            bom_jsonc.write_bytes(b"\xef\xbb\xbf" + b'// comment\n{"ok": true,}')
            self.assertEqual(ig.read_json(bom_jsonc)[1], {"ok": True})
            agent = td / "sample.md"
            agent.write_text(
                "---\nname: sample\ndescription: >-\n  - not a tool\ntools:\n  - view_file\n---\n\nBody\n",
                encoding="utf-8",
            )
            rendered = inst.opencode_agent(agent).decode("utf-8")
            self.assertIn('"read"', rendered)
            self.assertNotIn("not a tool", rendered.split("---", 2)[1])

    def test_install_check_reports_missing_and_ok(self):
        inst = load_module("install", "install.py")
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            roots = {
                "codex": home / ".codex",
                "opencode": home / ".config/opencode",
                "antigravity": home / ".gemini/config",
            }
            self.assertEqual(inst.check_installation(home, ["antigravity"], roots), 1)

    def test_version_parsing_and_ensure_tools_install_and_upgrade(self):
        inst = load_module("install", "install.py")
        self.assertEqual(inst._parse_version("1.5.0"), (1, 5, 0))
        self.assertEqual(inst._parse_version("git version 2.53.0.windows.1"), (2, 53, 0))
        self.assertEqual(inst._parse_version("v24.14.1"), (24, 14, 1))
        self.assertEqual(inst._parse_version("betterleaks version 1.10.1"), (1, 10, 1))
        self.assertEqual(inst._parse_version("code-review-graph 2.4.0.1"), (2, 4, 0))
        self.assertIsNone(inst._parse_version("no version here"))

        graphify_spec = next(s for s in inst._tool_specs() if s["name"] == "graphify")
        self.assertTrue(all("graphifyy" in cmd for cmd in graphify_spec["install"]))
        self.assertTrue(all("graphifyy" in cmd for cmd in graphify_spec["upgrade"]))

        state = {"bun_ver": (1, 3, 0), "jq": None}
        ran = []

        def fake_find(name, extra_finder=None):
            if name == "bun":
                return "/fake/bun"
            if name == "jq":
                return state["jq"]
            return "/fake/ok"

        def fake_ver(cmd):
            return state["bun_ver"] if cmd == "/fake/bun" else (1, 0, 0)

        def fake_run(cmd, check=True, timeout=600):
            ran.append(cmd)
            if cmd[0] == "/fake/bun" and cmd[1] == "upgrade":
                state["bun_ver"] = (1, 5, 0)
            if "jq" in cmd:
                state["jq"] = "/fake/jq"

        specs = [
            {
                "name": "bun",
                "required": True,
                "min_version": (1, 4, 2),
                "finder": lambda: "/fake/bun",
                "install": [["fake-pm", "install", "bun"]],
                "upgrade": [["fake-pm", "upgrade", "bun"]],
            },
            {
                "name": "jq",
                "required": False,
                "min_version": None,
                "finder": lambda: state["jq"],
                "install": [["fake-pm", "install", "jq"]],
                "upgrade": [["fake-pm", "upgrade", "jq"]],
            },
            {
                "name": "git",
                "required": True,
                "min_version": None,
                "finder": lambda: "/fake/ok",
                "install": [["fake-pm", "install", "git"]],
                "upgrade": [],
            },
        ]
        with mock.patch.object(inst, "_find_tool", side_effect=fake_find), \
                mock.patch.object(inst, "_get_tool_version", side_effect=fake_ver), \
                mock.patch.object(inst, "_pick_cmd", side_effect=lambda cands: cands[0]), \
                mock.patch.object(inst, "_add_to_process_path"), \
                mock.patch.object(inst.subprocess, "run", side_effect=fake_run):
            results = inst.ensure_tools(specs)

        self.assertEqual(ran, [["/fake/bun", "upgrade"], ["fake-pm", "install", "jq"]])
        joined = "\n".join(results)
        self.assertIn("bun: upgraded to 1.5.0", joined)
        self.assertIn("jq: installed via fake-pm", joined)
        self.assertIn("git: already available", joined)

    def test_gstack_runtime_rejects_outdated_bun(self):
        gs = load_module("gstack_runtime", "gstack_runtime.py")
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            with mock.patch.object(gs.shutil, "which", return_value="/fake/git"), \
                    mock.patch.object(gs, "_find_bun", return_value="/fake/bun"), \
                    mock.patch.object(gs, "_find_bash", return_value="/fake/bash"), \
                    mock.patch.object(gs, "_get_bun_version", return_value=(1, 3, 9)):
                with self.assertRaisesRegex(ValueError, "Bun >= 1.4.2"):
                    gs.install(home, ["codex"])

    def test_code_search_guard_regressions(self):
        guard = load_module("code_search_guard", "hooks/code_search_guard.py")
        for inc in (["*.{md,py}"], ["!*.md"], ["*.yaml"]):
            with self.subTest(grep_deny=inc):
                self.assertEqual(guard.check_grep_search({"SearchPath": "docs/", "Includes": inc})["decision"], "deny")
        for cmd in (
            "rg -g*.py foo docs/",
            "rg -e foo -g*.py docs/",
            'rg -g "*.{ts,js}" foo docs/',
            'rg -g "*.{md,py}" foo docs/',
            "rg --glob=*.{py,md} foo docs/",
            'rg foo --glob "!*.md" docs/',
            "rg -t py foo docs/",
            "rg -tpy foo docs/",
            'rg --glob-case-insensitive "*.py" foo docs/',
            'rg -g "*.yaml" foo docs/',
            'bash -ce "rg foo src/"',
            r'grep -rn "foo" "docs\sub\" && rg bar src/',
            "rg foo docs/app.json",
            "rg foo docs/run.sh",
            "git -C docs grep foo ../src",
        ):
            with self.subTest(deny=cmd):
                self.assertEqual(guard.check_run_command({"CommandLine": cmd})["decision"], "deny")
        for cmd in (
            "git -C docs grep foo",
            'rg -g "*.{md,txt}" foo docs/',
            r'grep -rn "foo" "docs\sub\"',
            "git -c core.pager=grep grep foo docs/",
        ):
            with self.subTest(allow=cmd):
                self.assertEqual(guard.check_run_command({"CommandLine": cmd})["decision"], "allow")

    def test_git_commit_guard_regressions(self):
        guard = load_module("git_commit_guard", "hooks/git_commit_guard.py")
        for cmd in (
            'git -c alias.x="!git commit" x',
            'echo "git commit" | iex',
            '"git commit" | iex',
            "xargs -a cmds.txt git commit",
            'bash -ce "git commit -m x"',
            'bun -e \'Bun.spawn(["git","commit"])\'',
            'perl -e \'system("git commit")\'',
            'ruby -e \'system("git commit")\'',
            'deno eval \'new Deno.Command("git",{args:["commit"]})\'',
            'Start-Process git -ArgumentList "commit","-m","x"',
            "&(Get-Command git) commit -m x",
        ):
            with self.subTest(block=cmd):
                self.assertTrue(guard.inspect_command(cmd))
        self.assertEqual(guard.extract_git_dir("git -C clean_repo status && git commit -m x", "/ws"), "/ws")
        self.assertTrue(guard.extract_git_dir("git -C repoA -C sub commit -m x", "/ws").replace("\\", "/").endswith("repoA/sub"))
        self.assertTrue(guard.extract_git_dir("cd myrepo && git commit -m x", "/ws").replace("\\", "/").endswith("myrepo"))
        self.assertTrue(guard.extract_git_dir("git --git-dir /tmp/myrepo/.git commit -m x", "/ws").replace("\\", "/").endswith("myrepo"))
        list_cmd = subprocess.list2cmdline(["git", "-C", "C:/my repo", "commit", "-m", "hi"])
        self.assertEqual(guard.extract_git_dir(list_cmd, "/ws"), "C:/my repo")

    def test_install_and_integrations_regressions(self):
        inst = load_module("install", "install.py")
        ig = load_module("integrations", "integrations.py")
        with tempfile.TemporaryDirectory() as raw:
            td = Path(raw)
            dup = td / "dup.json"
            dup.write_text('{"a": 1, "a": 2}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Duplicate key"):
                inst.read_json(dup)

            bom_toml = td / "config.toml"
            bom_toml.write_bytes(b"\xef\xbb\xbf" + b'[mcp_servers.custom]\ncommand = "x"\n')
            results = ig.configure_codex(bom_toml, None)
            self.assertTrue(any("context7" in r for r in results))

            inline_toml = td / "inline.toml"
            inline_toml.write_text('mcp_servers = { custom = { command = "x" } }\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "inline table"):
                ig.configure_codex(inline_toml, None)

        with mock.patch.object(sys, "argv", ["install.py", "--with-tools", "--no-tools"]):
            self.assertEqual(inst.main(), 1)

        with mock.patch.object(inst, "_find_tool", side_effect=lambda name, *_: "/fake/jq" if name == "jq" else None), \
                mock.patch.object(inst.shutil, "which", return_value=None):
            notes = "\n".join(inst.tool_setup_notes([]))
            self.assertIn("jq is installed at /fake/jq", notes)
            self.assertIn("Restart your terminal", notes)

        state = {"ver": (1, 3, 0)}
        ran = []

        def fake_run(cmd, check=True, timeout=600):
            ran.append(cmd)
            if cmd == ["/fake/bun", "upgrade"]:
                raise subprocess.CalledProcessError(1, cmd)
            state["ver"] = (1, 5, 0)

        specs = [{
            "name": "bun",
            "required": True,
            "min_version": (1, 4, 2),
            "finder": lambda: "/fake/bun",
            "install": [["pm", "install", "bun"]],
            "upgrade": [["pm", "upgrade", "bun"]],
        }]
        with mock.patch.object(inst, "_find_tool", return_value="/fake/bun"), \
                mock.patch.object(inst, "_get_tool_version", side_effect=lambda *_: state["ver"]), \
                mock.patch.object(inst, "_pick_cmd", side_effect=lambda cands: cands[0]), \
                mock.patch.object(inst, "_add_to_process_path"), \
                mock.patch.object(inst.subprocess, "run", side_effect=fake_run):
            res = inst.ensure_tools(specs)
        self.assertEqual(ran, [["/fake/bun", "upgrade"], ["pm", "upgrade", "bun"]])
        self.assertIn("upgraded to 1.5.0", res[0])

    def test_gravitas_detect_project_finds_python_repo(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "payload/skills/gravitas/scripts/detect_project.py"), str(ROOT)],
            text=True, capture_output=True, check=True,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["language"], "python")
        self.assertGreater(data["source_files"], 0)
        self.assertTrue(data["validators"])


if __name__ == "__main__":
    unittest.main()
