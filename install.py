#!/usr/bin/env python3
"""Install the portable B-flow runtime into user-level host configuration."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile

sys.dont_write_bytecode = True

if sys.version_info < (3, 11):
    sys.exit("B-flow requires Python 3.11 or newer. Run the installer with a compatible Python interpreter.")

SOURCE = Path(__file__).resolve().parent
HOSTS = ("codex", "opencode", "antigravity")


def encode(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()


def read_json(path):
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected an object in {path}")
    return value


def hash_bytes(data):
    return hashlib.sha256(data).hexdigest()


def reject_symlinks(path, base):
    path = path.absolute()
    base = base.absolute()
    if not path.is_relative_to(base):
        raise ValueError(f"Path is outside the permitted profile: {path}")
    for parent in (path, *path.parents):
        if parent == base.parent:
            break
        if parent.is_symlink():
            raise ValueError(f"Refusing symlink in installation path: {parent}")


def install(home, selected_hosts, host_roots):
    root = home / ".local/share/bflow-framework"
    marker = root / "installed-files.json"
    reject_symlinks(marker, home)
    reject_symlinks(root / "install-report.json", home)
    previous = read_json(marker)
    old = previous.get("files", {})
    old_external = previous.get("external", {})
    registrations = previous.get("registrations", {}).copy()
    python = shlex.quote(sys.executable)
    planned = {}
    for directory in ("runtime", "adapters", "hooks"):
        for source in (SOURCE / directory).rglob("*"):
            if source.is_file() and "__pycache__" not in source.parts:
                planned[root / source.relative_to(SOURCE)] = source.read_bytes()
    for name in ("manifest.json", "integrations.py"):
        source = SOURCE / name
        if source.exists():
            planned[root / name] = source.read_bytes()
    for path, data in planned.items():
        reject_symlinks(path, home)
        if path.exists() and path.read_bytes() != data:
            rel = str(path.relative_to(root))
            if old.get(rel) != hash_bytes(path.read_bytes()):
                raise ValueError(f"Refusing to overwrite modified file: {path}")
    runtime = root / "runtime/bflow_hook.py"
    skill = ("---\nname: b-flow\ndescription: Run the B-flow development workflow.\n---\n\n"
             "Run the installed runtime from the current project directory.\n\n"
             f"`{python} {shlex.quote(str(runtime))} --handoff` shows integration setup.\n"
             f"`{python} {shlex.quote(str(runtime))} --stage <stage> --workspace <project>` activates a stage.\n"
             f"`{python} {shlex.quote(str(runtime))} --status --workspace <project>` shows progress.\n")
    skill_path = home / ".agents/skills/b-flow/SKILL.md"
    external = {skill_path: skill.encode()}
    obsolete = []
    if "antigravity" in selected_hosts:
        external[host_roots["antigravity"] / "skills/b-flow/SKILL.md"] = skill.encode()
    if "opencode" in selected_hosts:
        reject_symlinks(host_roots["opencode"] / "plugins/bflow-framework.ts", home if host_roots["opencode"].is_relative_to(home) else host_roots["opencode"])
        external[host_roots["opencode"] / "skills/b-flow/SKILL.md"] = skill.encode()
        try:
            from integrations import opencode_major
            major = opencode_major()
        except ImportError:
            major = None
        version = "v1" if major == 1 else "v2"
        template = "opencode.mjs" if version == "v1" else "opencode-v2.ts"
        suffix = "mjs" if version == "v1" else "ts"
        plugin = (SOURCE / "adapters" / template).read_text(encoding="utf-8")
        plugin = plugin.replace("__BFLOW_RUNTIME__", json.dumps(str(runtime))).replace("__BFLOW_PYTHON__", json.dumps(sys.executable))
        external[host_roots["opencode"] / f"plugins/bflow-framework.{suffix}"] = plugin.encode()
        old_suffix = "ts" if suffix == "mjs" else "mjs"
        old_plugin = host_roots["opencode"] / f"plugins/bflow-framework.{old_suffix}"
        reject_symlinks(old_plugin, home if old_plugin.is_relative_to(home) else host_roots["opencode"])
        if old_plugin.exists():
            if old_external.get(str(old_plugin)) != hash_bytes(old_plugin.read_bytes()):
                raise ValueError(f"Conflicting existing file: {old_plugin}")
            obsolete.append(old_plugin)
        command = f"Run `{python} {shlex.quote(str(runtime))} --handoff` and follow its B-flow integration guidance.\n"
        external[host_roots["opencode"] / "commands/b-flow.md"] = command.encode()
        for stage in ("b-preplan", "b-plan", "b-plan-review", "b-implement", "b-test", "b-review-refactor"):
            command = f"Run `{python} {shlex.quote(str(runtime))} --stage {stage} --workspace .` and follow the resulting contract.\n"
            external[host_roots["opencode"] / f"commands/{stage}.md"] = command.encode()
    for path, data in external.items():
        reject_symlinks(path, home if path.is_relative_to(home) else host_roots["opencode"])
        if path.exists() and path.read_bytes() != data and old_external.get(str(path)) != hash_bytes(path.read_bytes()):
            raise ValueError(f"Conflicting existing file: {path}")
    config_plans = {}
    if "codex" in selected_hosts:
        path = host_roots["codex"] / "hooks.json"
        reject_symlinks(path, home if path.is_relative_to(home) else host_roots["codex"])
        config = read_json(path)
        hooks = config.setdefault("hooks", {})
        entries = hooks.setdefault("UserPromptSubmit", [])
        if not isinstance(entries, list):
            raise ValueError(f"Invalid UserPromptSubmit in {path}")
        command = python + " " + shlex.quote(str(root / "adapters/codex.py"))
        entry = {"hooks": [{"type": "command", "command": command, "timeout": 20}]}
        old_entry = registrations.get("codex_prompt")
        if old_entry and old_entry in entries and old_entry != entry:
            entries[entries.index(old_entry)] = entry
        elif entry not in entries:
            entries.append(entry)
        registrations["codex_prompt"] = entry
        pretool = hooks.setdefault("PreToolUse", [])
        if not isinstance(pretool, list):
            raise ValueError(f"Invalid PreToolUse in {path}")
        pretool_entry = {"matcher": "^Bash$", "hooks": [{"type": "command", "command": command, "timeout": 20}]}
        old_pretool = registrations.get("codex_pretool")
        if old_pretool and old_pretool in pretool and old_pretool != pretool_entry:
            pretool[pretool.index(old_pretool)] = pretool_entry
        elif pretool_entry not in pretool:
            pretool.append(pretool_entry)
        registrations["codex_pretool"] = pretool_entry
        config_plans[path] = encode(config)
    if "antigravity" in selected_hosts:
        path = host_roots["antigravity"] / "hooks.json"
        reject_symlinks(path, home)
        config = read_json(path)
        command = python + " " + shlex.quote(str(runtime))
        entry = {
            "enabled": True,
            "PreInvocation": [{"type": "command", "command": command, "timeout": 15}],
            "PreToolUse": [{"matcher": "grep_search|run_command|manage_task|send_command_input", "hooks": [{
                "type": "command", "command": python + " " + shlex.quote(str(root / "adapters/antigravity.py")), "timeout": 15,
            }]}],
        }
        old_entry = registrations.get("antigravity")
        if "b-flow" in config and config["b-flow"] != entry and config["b-flow"] != old_entry:
            raise ValueError(f"Conflicting b-flow registration: {path}")
        config["b-flow"] = entry
        registrations["antigravity"] = entry
        config_plans[path] = encode(config)
    all_files = {**planned, **external, **config_plans}
    for path, data in all_files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_bytes() != data:
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".bflow-", delete=False) as temporary:
                temporary.write(data)
                temporary_path = Path(temporary.name)
            try:
                os.replace(temporary_path, path)
            finally:
                temporary_path.unlink(missing_ok=True)
    for path in obsolete:
        path.unlink()
        old_external.pop(str(path), None)
    marker.write_bytes(encode({
        "files": {str(p.relative_to(root)): hash_bytes(d) for p, d in planned.items()},
        "external": {**old_external, **{str(p): hash_bytes(d) for p, d in external.items()}},
        "registrations": registrations,
    }))
    print("Installed B-flow for " + ", ".join(selected_hosts))
    print(f"Runtime: {runtime}")
    report = ["Registered hosts: " + ", ".join(selected_hosts), "Runtime: " + str(runtime)]
    if "opencode" in selected_hosts and major is None:
        report.append("OpenCode version not detected; v2 adapter selected. Verify the installed host version.")
    try:
        from integrations import configure_integrations
    except ImportError as exc:
        if exc.name != "integrations":
            raise
        report.append("Integration installer is unavailable; use --handoff for setup.")
    else:
        report.extend(configure_integrations(home, selected_hosts, root, host_roots=host_roots))
    (root / "install-report.json").write_bytes(encode({"results": report}))
    for line in report:
        print(line)
    print(f"Agent handoff: {python} {shlex.quote(str(runtime))} --handoff")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, help="install into an isolated home directory")
    parser.add_argument("--host", action="append", choices=HOSTS, help="target host (repeatable)")
    args = parser.parse_args()
    home = (args.home or Path.home()).expanduser().resolve()
    isolated = args.home is not None
    roots = {
        "codex": home / ".codex" if isolated else Path(os.environ.get("CODEX_HOME", home / ".codex")).expanduser(),
        "opencode": (home / ".config" if isolated else Path(os.environ.get("XDG_CONFIG_HOME", home / ".config")).expanduser()) / "opencode",
        "antigravity": home / ".gemini/config",
    }
    try:
        install(home, list(dict.fromkeys(args.host or HOSTS)), roots)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"B-flow installation failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
