import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1]
STAGES = (
    ("b-preplan", "Pre-Planning"),
    ("b-plan", "Plan Drafting"),
    ("b-plan-review", "Plan Review"),
    ("b-implement", "Implementation"),
    ("b-test", "Testing"),
    ("b-review-refactor", "Review, Refactor"),
)


class GlobalInstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.other_workspace = self.root / "another-workspace"
        self.other_workspace.mkdir()
        self.package = self.root / "independent-copy"
        shutil.copytree(SOURCE, self.package, ignore=shutil.ignore_patterns(".git", "__pycache__", ".code-review-graph", "graphify-out", ".unlazy", ".DS_Store"))
        (self.package / 'gstack_runtime.py').write_text("from pathlib import Path\ndef install(home, hosts): return home / 'fake-gstack'\ndef ensure_browser(home): pass\n")
        self.installed = self.home / ".local" / "share" / "bflow-framework"
        self.env = dict(os.environ)
        self.env.update(HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / ".config"))
        self.env.pop("CODEX_HOME", None)
        self.env.pop("BUILD_MATE_BFLOW_SESSION_ID", None)
        self.env.pop("BUILD_MATE_BFLOW_TURN_ID", None)

    def command(self, *args, payload=None, cwd=None, check=True):
        proc = subprocess.run(
            [sys.executable, *map(str, args)],
            input=json.dumps(payload) if payload is not None else None,
            text=True,
            capture_output=True,
            cwd=cwd or self.workspace,
            env=self.env,
            timeout=30,
        )
        if check:
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc

    def install(self, *args, check=True):
        return self.command(self.package / "install.py", "--home", self.home, *args, check=check)

    def hook(self, path, payload, cwd=None):
        result = self.command(path, payload=payload, cwd=cwd)
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as error:
            self.fail(f"Invalid hook output: {result.stdout!r} ({error})")

    def set_opencode_version(self, major):
        bin_dir = self.root / "bin"
        bin_dir.mkdir(exist_ok=True)
        if os.name == "nt":
            shim_cmd = bin_dir / "opencode.cmd"
            shim_cmd.write_text(f"@echo off\r\necho {major}.0.0\r\n", encoding="utf-8")
        shim = bin_dir / "opencode"
        shim.write_text(f"#!/bin/sh\nprintf '{major}.0.0\\n'\n", encoding="utf-8")
        shim.chmod(0o755)
        self.env["PATH"] = str(bin_dir) + os.pathsep + self.env.get("PATH", "")

    def test_standalone_install_registers_three_hosts_and_reinstall_preserves_settings(self):
        codex = self.home / ".codex" / "hooks.json"
        codex.parent.mkdir(parents=True)
        existing = {"hooks": {"UserPromptSubmit": [{"matcher": "pre-existing", "hooks": []}]}}
        codex.write_text(json.dumps(existing), encoding="utf-8")
        self.install()
        self.assertTrue((self.installed / "runtime" / "bflow_hook.py").is_file())
        first = json.loads(codex.read_text(encoding="utf-8"))
        self.assertIn(existing["hooks"]["UserPromptSubmit"][0], first["hooks"]["UserPromptSubmit"])
        self.install()
        self.assertEqual(first, json.loads(codex.read_text(encoding="utf-8")))
        self.assertTrue(any((self.home / ".config" / "opencode" / "plugins").glob("*bflow*")))
        self.assertTrue((self.home / ".gemini" / "config" / "hooks.json").is_file())
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_all_stages_progress_with_independent_workspace_state(self):
        self.install("--host", "antigravity")
        runtime = self.installed / "runtime" / "bflow_hook.py"
        for stage, expected in STAGES:
            output = self.command(runtime, "--stage", stage, "--workspace", self.workspace).stdout
            self.assertIn(expected, output)
        self.command(runtime, "--stage", "b-test", "--workspace", self.workspace)
        first = self.command(runtime, "--status", "--workspace", self.workspace).stdout
        self.assertIn("`b-test`: 2 run(s)", first)
        second = self.command(runtime, "--status", "--workspace", self.other_workspace).stdout
        self.assertIn("No active workflow", second)
        self.command(runtime, "--stage", "b-plan", "--workspace", self.other_workspace)
        self.assertIn("b-review-refactor", self.command(runtime, "--status", "--workspace", self.workspace).stdout)
        self.assertIn("b-plan", self.command(runtime, "--status", "--workspace", self.other_workspace).stdout)
        self.assertEqual(list(self.workspace.iterdir()), [])
        self.assertEqual(list(self.other_workspace.iterdir()), [])

    def test_parallel_repeatable_stages_keep_each_iteration(self):
        self.install("--host", "antigravity")
        runtime = self.installed / "runtime" / "bflow_hook.py"
        processes = [
            subprocess.Popen(
                [sys.executable, str(runtime), "--stage", "b-test", "--workspace", str(self.workspace)],
                cwd=self.workspace, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            for _ in range(8)
        ]
        for process in processes:
            stdout, stderr = process.communicate(timeout=30)
            self.assertEqual(process.returncode, 0, stdout + stderr)
        status = self.command(runtime, "--status", "--workspace", self.workspace).stdout
        self.assertIn("`b-test`: 8 run(s)", status)

    def test_native_codex_and_antigravity_hook_payloads(self):
        self.install()
        runtime = self.installed / "runtime" / "bflow_hook.py"
        result = self.hook(runtime, {"lastUserInput": "b-preplan for phase 2", "workspacePaths": [str(self.workspace)]})
        self.assertIn("Pre-Planning", result["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(self.hook(runtime, {"lastUserInput": "hello", "workspacePaths": [str(self.workspace)]}), {})
        codex = self.installed / "adapters" / "codex.py"
        result = self.hook(codex, {"hook_event_name": "UserPromptSubmit", "prompt": "b-plan", "cwd": str(self.workspace), "session_id": "session", "turn_id": "turn"})
        self.assertIn("Plan Drafting", result["hookSpecificOutput"]["additionalContext"])

    def test_codex_command_guard_requests_commit_confirmation(self):
        self.install("--host", "codex")
        codex = self.installed / "adapters" / "codex.py"
        result = self.hook(codex, {
            "hook_event_name": "PreToolUse",
            "tool_input": {"command": "git commit -m example"},
            "cwd": str(self.workspace),
        })
        self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "ask")
        allowed = self.hook(codex, {
            "hook_event_name": "PreToolUse",
            "tool_input": {"command": "git status --short"},
            "cwd": str(self.workspace),
        })
        self.assertEqual(allowed, {})

    def test_antigravity_guard_requests_commit_confirmation(self):
        self.install("--host", "antigravity")
        guard = self.installed / "adapters" / "antigravity.py"
        result = self.hook(guard, {
            "workspace": str(self.workspace),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m example"}},
        })
        self.assertEqual(result["decision"], "force_ask")

    def test_opencode_plugin_executes_prompt_hook(self):
        if not shutil.which("node"):
            self.skipTest("Node is required by OpenCode")
        self.set_opencode_version(1)
        self.install("--host", "opencode")
        plugin = self.home / ".config" / "opencode" / "plugins" / "bflow-framework.mjs"
        script = """
            const { BFlow } = await import(process.argv[1]);
            const plugin = await BFlow({ directory: process.argv[2] });
            const output = { parts: [{ type: "text", text: "b-preplan" }] };
            await plugin["chat.message"]({ sessionID: "session", messageID: "message" }, output);
            console.log(JSON.stringify(output));
        """
        result = subprocess.run(
            ["node", "--input-type=module", "-e", script, plugin.as_uri(), str(self.workspace)],
            text=True, capture_output=True, cwd=self.workspace, env=self.env, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertIn("Pre-Planning", output["parts"][-1]["text"])
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_conflicting_global_plugin_is_not_replaced(self):
        self.set_opencode_version(1)
        plugin = self.home / ".config" / "opencode" / "plugins" / "bflow-framework.mjs"
        plugin.parent.mkdir(parents=True)
        plugin.write_text("existing user file\n", encoding="utf-8")
        result = self.install("--host", "opencode")
        self.assertEqual(plugin.read_text(encoding="utf-8"), "existing user file\n")
        self.assertIn("bflow-framework.mjs", result.stdout + result.stderr)
        self.assertIn("skipped", (result.stdout + result.stderr).lower())
        self.assertTrue((self.installed / "runtime" / "bflow_hook.py").is_file())
        self.assertTrue((self.home / ".config" / "opencode" / "skills" / "b-flow" / "SKILL.md").is_file())

    def test_isolated_home_rejects_symlink_escape_and_ignores_host_overrides(self):
        outside = self.root / "outside"
        outside.mkdir()
        self.env.update(CODEX_HOME=str(outside), XDG_CONFIG_HOME=str(outside))
        config = self.home / ".config"
        try:
            config.symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows Developer Mode / symlink privilege required")
            raise
        result = self.install("--host", "opencode", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("symlink", (result.stdout + result.stderr).lower())
        self.assertEqual(list(outside.iterdir()), [])
        config.unlink()

        self.install("--host", "codex", "--host", "opencode")
        self.assertTrue((self.home / ".codex" / "hooks.json").exists())
        self.assertTrue((self.home / ".config" / "opencode" / "plugins").is_dir())
        self.assertEqual(list(outside.iterdir()), [])

    def test_opencode_v2_plugin_hooks_prompt_and_tool(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node is required by OpenCode")
        version = subprocess.run([node, "--version"], text=True, capture_output=True, check=True).stdout
        if int(version.lstrip("v").split(".", 1)[0]) < 22:
            self.skipTest("Node 22 or newer is needed to execute TypeScript in this fixture")
        self.set_opencode_version(2)
        self.install("--host", "opencode")
        root = self.home / ".config" / "opencode"
        module = root / "node_modules" / "@opencode" / "plugin"
        module.mkdir(parents=True)
        (module / "package.json").write_text(
            json.dumps({"name": "@opencode/plugin", "type": "module", "exports": "./index.js"}),
            encoding="utf-8",
        )
        (module / "index.js").write_text(
            "export const Plugin = { define: value => value };\n", encoding="utf-8",
        )
        script = """
            const plugin = (await import(process.argv[1])).default;
            const hooks = {};
            const register = kind => async (name, callback) => {
              hooks[kind + "." + name] = callback;
              return { dispose() {} };
            };
            plugin.setup({
              location: { directory: process.argv[2] },
              session: { hook: register("session"), get: async () => ({}) },
              permission: { hook: register("permission") },
            });
            const event = { prompt: { text: "b-preplan" } };
            await hooks["session.prompt"](event);
            const permission = { action: "bash", resources: ["git commit -m example"] };
            hooks["permission.evaluate"](permission);
            const commitBlocked = permission.effect === "ask" && /confirmation/i.test(permission.message);
            console.log(JSON.stringify({ text: event.prompt.text, commitBlocked }));
        """
        result = subprocess.run(
            [node, "--experimental-strip-types", "--input-type=module", "-e", script,
             (root / "plugins" / "bflow-framework.ts").as_uri(), str(self.workspace)],
            text=True, capture_output=True, cwd=self.workspace, env=self.env, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        result = json.loads(result.stdout)
        self.assertIn("Pre-Planning", result["text"])
        self.assertTrue(result["commitBlocked"])

    def test_public_context7_registration_preserves_other_mcp_servers(self):
        self.set_opencode_version(1)
        codex = self.home / ".codex" / "config.toml"
        antigravity = self.home / ".gemini" / "config" / "mcp_config.json"
        opencode = self.home / ".config" / "opencode" / "opencode.json"
        for path in (codex, antigravity, opencode):
            path.parent.mkdir(parents=True, exist_ok=True)
        codex.write_text('[mcp_servers.custom]\ncommand = "example-custom"\n', encoding="utf-8")
        antigravity.write_text(json.dumps({"mcpServers": {"custom": {"command": "example-custom"}}}), encoding="utf-8")
        opencode.write_text(json.dumps({"mcp": {"custom": {"type": "local", "command": ["example-custom"]}}}), encoding="utf-8")

        self.install()

        codex_config = codex.read_text(encoding="utf-8")
        self.assertIn('command = "example-custom"', codex_config)
        self.assertIn("[mcp_servers.context7]", codex_config)
        self.assertIn("https://mcp.context7.com/mcp/oauth", codex_config)
        antigravity_servers = json.loads(antigravity.read_text(encoding="utf-8"))["mcpServers"]
        self.assertEqual(antigravity_servers["custom"], {"command": "example-custom"})
        self.assertIn("https://mcp.context7.com/mcp/oauth", json.dumps(antigravity_servers["context7"]))
        opencode_servers = json.loads(opencode.read_text(encoding="utf-8"))["mcp"]
        self.assertEqual(opencode_servers["custom"], {"type": "local", "command": ["example-custom"]})
        self.assertIn("https://mcp.context7.com/mcp/oauth", json.dumps(opencode_servers["context7"]))

    def test_existing_context7_registration_is_preserved_and_reported(self):
        self.set_opencode_version(1)
        codex = self.home / ".codex" / "config.toml"
        antigravity = self.home / ".gemini" / "config" / "mcp_config.json"
        opencode = self.home / ".config" / "opencode" / "opencode.json"
        for path in (codex, antigravity, opencode):
            path.parent.mkdir(parents=True, exist_ok=True)
        codex_original = '[mcp_servers.context7]\ncommand = "already-installed"\n'
        antigravity_context7 = {"command": "already-installed"}
        opencode_context7 = {"type": "local", "command": ["already-installed"]}
        codex.write_text(codex_original, encoding="utf-8")
        antigravity.write_text(json.dumps({"mcpServers": {"context7": antigravity_context7}}), encoding="utf-8")
        opencode.write_text(json.dumps({"mcp": {"context7": opencode_context7}}), encoding="utf-8")

        result = self.install()

        self.assertIn(codex_original, codex.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(antigravity.read_text(encoding="utf-8"))["mcpServers"]["context7"], antigravity_context7)
        self.assertEqual(json.loads(opencode.read_text(encoding="utf-8"))["mcp"]["context7"], opencode_context7)
        output = (result.stdout + result.stderr).lower()
        self.assertIn("context7", output)
        self.assertIn("skipped", output)

    def test_existing_mcp_is_skipped_while_missing_mcp_is_registered(self):
        self.set_opencode_version(2)
        graph_bin = self.root / "bin" / "code-review-graph"
        graph_bin.parent.mkdir(exist_ok=True)
        if os.name == "nt":
            (graph_bin.parent / "code-review-graph.cmd").write_text("@echo off\r\nexit /b 0\r\n", encoding="utf-8")
        graph_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        graph_bin.chmod(0o755)
        self.env["PATH"] = str(graph_bin.parent) + os.pathsep + self.env.get("PATH", "")

        codex = self.home / ".codex" / "config.toml"
        antigravity = self.home / ".gemini" / "config" / "mcp_config.json"
        opencode = self.home / ".config" / "opencode" / "opencode.json"
        for path in (codex, antigravity, opencode):
            path.parent.mkdir(parents=True, exist_ok=True)
        codex_original = '[mcp_servers.context7]\ncommand = "already-installed"\n'
        antigravity_context7 = {"command": "already-installed"}
        opencode_context7 = {"type": "local", "command": ["already-installed"]}
        codex.write_text(codex_original, encoding="utf-8")
        antigravity.write_text(json.dumps({"mcpServers": {"context7": antigravity_context7}}), encoding="utf-8")
        opencode.write_text(json.dumps({"mcp": {"context7": opencode_context7}}), encoding="utf-8")

        self.install()

        self.assertIn('command = "already-installed"', codex.read_text(encoding="utf-8"))
        self.assertIn("[mcp_servers.code-review-graph]", codex.read_text(encoding="utf-8"))
        antigravity_servers = json.loads(antigravity.read_text(encoding="utf-8"))["mcpServers"]
        self.assertEqual(antigravity_servers["context7"], antigravity_context7)
        self.assertIn("code-review-graph", antigravity_servers)
        opencode_mcp = json.loads(opencode.read_text(encoding="utf-8"))["mcp"]
        self.assertEqual(opencode_mcp["context7"], opencode_context7)
        self.assertIn("code-review-graph", opencode_mcp["servers"])

    def test_opencode_v2_context7_registration_preserves_other_servers(self):
        self.set_opencode_version(2)
        opencode = self.home / ".config" / "opencode" / "opencode.json"
        opencode.parent.mkdir(parents=True)
        existing = {"type": "local", "command": ["example-custom"]}
        opencode.write_text(json.dumps({"mcp": {"servers": {"custom": existing}}}), encoding="utf-8")
        self.install("--host", "opencode")
        servers = json.loads(opencode.read_text(encoding="utf-8"))["mcp"]["servers"]
        self.assertEqual(servers["custom"], existing)
        self.assertEqual(servers["context7"]["url"], "https://mcp.context7.com/mcp/oauth")

    def test_opencode_v2_null_mcp_servers_defers_without_modifying_config(self):
        self.set_opencode_version(2)
        opencode = self.home / ".config" / "opencode" / "opencode.json"
        opencode.parent.mkdir(parents=True)
        original = json.dumps({"mcp": {"servers": None}})
        opencode.write_text(original, encoding="utf-8")
        result = self.install("--host", "opencode")
        self.assertEqual(opencode.read_text(encoding="utf-8"), original)
        self.assertIn("opencode: public MCP setup deferred", result.stdout)

    def test_installed_handoff_covers_manifest_and_stage_dependencies(self):
        self.install("--host", "codex")
        manifest = json.loads((self.installed / "manifest.json").read_text(encoding="utf-8"))
        self.assertGreater(len(manifest["components"]), 0)
        kinds = {component["kind"] for component in manifest["components"]}
        self.assertTrue({"hook", "command", "skill", "mcp", "plugin", "tool"} <= kinds)
        handoff = self.command(self.installed / "runtime" / "bflow_hook.py", "--handoff").stdout
        for component in manifest["components"]:
            for key in ("kind", "id", "status", "setup"):
                self.assertTrue(component.get(key), component)
            self.assertIn(component["id"], handoff)
            self.assertIn(component["status"], handoff)
            self.assertIn(component["setup"], handoff)
        for stage, _ in STAGES:
            self.assertIn(f"- {stage}: skills=", handoff)


    def test_existing_gstack_plugin_is_skipped_without_blocking_install(self):
        gstack_dir = self.home / '.claude' / 'skills' / 'gstack'
        gstack_dir.mkdir(parents=True)
        (gstack_dir / 'user-file').write_text('preserve', encoding='utf-8')
        (self.package / 'gstack_runtime.py').write_text(
            "def install(home, hosts): raise ValueError(f'An existing gstack installation was preserved: {home / \".claude/skills/gstack\"}')\n"
        )
        result = self.install('--host', 'codex')
        self.assertEqual((gstack_dir / 'user-file').read_text(encoding='utf-8'), 'preserve')
        self.assertIn('skipped existing', result.stdout.lower())
        self.assertTrue((self.home / '.codex' / 'hooks.json').is_file())
        self.assertTrue((self.installed / 'runtime' / 'bflow_hook.py').is_file())

    def test_gstack_failure_leaves_host_configuration_unmodified(self):
        (self.package / 'gstack_runtime.py').write_text("def install(home, hosts): raise ValueError('simulated gstack failure')\n")
        result = self.install('--host', 'codex', check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('simulated gstack failure', result.stderr)
        self.assertFalse((self.home / '.codex').exists())
        self.assertFalse(self.installed.exists())

    def test_gstack_only_does_not_register_hosts(self):
        result = self.install('--gstack-only', '--host', 'codex')
        self.assertIn('gstack runtime:', result.stdout)
        self.assertFalse((self.home / '.codex').exists())
        self.assertFalse(self.installed.exists())

    def test_gstack_browser_runs_without_registering_hosts(self):
        result = self.install('--gstack-browser')
        self.assertEqual(result.returncode, 0)
        self.assertFalse((self.home / '.codex').exists())
        self.assertFalse(self.installed.exists())


if __name__ == "__main__":
    unittest.main()
