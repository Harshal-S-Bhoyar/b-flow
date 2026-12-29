#!/usr/bin/env python3
"""Install the portable B-flow runtime into user-level host configuration."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib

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


def is_managed_file(path, old_external):
    if path.is_symlink() or not path.is_file():
        return False
    expected = old_external.get(str(path))
    if expected is None:
        return False
    return expected == hash_bytes(path.read_bytes())


def skill_already_exists(skill_dir, old_external):
    """Return True if a skill directory exists with non-B-flow or user-modified content."""
    if skill_dir.is_symlink():
        return True
    if not skill_dir.exists():
        return False
    if not skill_dir.is_dir():
        return True
    prefix = str(skill_dir) + os.sep
    had_managed = any(key.startswith(prefix) for key in old_external)
    if not had_managed:
        return True
    for entry in skill_dir.rglob("*"):
        if entry.is_symlink():
            return True
        if "__pycache__" in entry.relative_to(skill_dir).parts:
            continue
        if entry.is_dir():
            if str(entry) in old_external:
                return True
            continue
        if entry.is_file() and entry.name != ".DS_Store" and not is_managed_file(entry, old_external):
            return True
    return False


def plugin_already_exists(plugin_path, old_external):
    """Return True if a plugin file exists and is not an unmodified B-flow file."""
    if plugin_path.is_symlink():
        return True
    if not plugin_path.exists():
        return False
    return not is_managed_file(plugin_path, old_external)


def quote_arg(value):
    text = str(value)
    if os.name == "nt":
        return '"' + text.replace('"', '\\"') + '"'
    return shlex.quote(text)


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".bflow-", delete=False) as temporary:
        temporary.write(data)
        temporary_path = Path(temporary.name)
    try:
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def opencode_agent(source, *, allow_toolless=False, extra_body=""):
    original = source.read_text(encoding="utf-8")
    parts = original.split("---", 2)
    if len(parts) != 3 or parts[0].strip():
        raise ValueError(f"Invalid agent frontmatter: {source}")
    lines = parts[1].splitlines()
    description = next((line[len("description: "):] for line in lines if line.startswith("description: ")), "")
    tools = [line.strip()[2:] for line in lines if line.strip().startswith("- ")]
    action_map = {"view_file": "read", "grep_search": "grep", "find_by_name": "glob", "run_command": "shell", "write_to_file": "edit", "replace_file_content": "edit"}
    unknown = set(tools) - action_map.keys()
    if not description or unknown or (not tools and not allow_toolless):
        raise ValueError(f"Unsupported agent metadata in {source}: {sorted(unknown)}")
    actions = sorted({action_map[tool] for tool in tools}) if tools else ["glob", "grep", "read"]
    permissions = [{"action": "*", "resource": "*", "effect": "deny"}]
    permissions.extend({"action": action, "resource": "*", "effect": "allow"} for action in actions)
    frontmatter = {"name": source.stem, "description": description, "mode": "subagent", "permissions": permissions}
    body = parts[2].lstrip("\r\n") + extra_body
    return ("---\n" + "\n".join(f"{key}: {json.dumps(value)}" for key, value in frontmatter.items()) + "\n---\n\n" + body).encode()


def tool_setup_notes(selected_hosts):
    """Return dynamic setup hints for optional host/skill tools without changing user PATH."""
    notes = []
    if "codex" in selected_hosts and not shutil.which("codex"):
        notes.append(
            "Optional (Codex): codex CLI not found on PATH. Install it "
            "(e.g. npm install -g @openai/codex) or add its bin folder to your user profile PATH "
            "(or ask your agent to add it) before testing Codex host discovery."
        )
    if not shutil.which("ffmpeg"):
        notes.append(
            "Optional (unslop story.mjs): ffmpeg not found on PATH. Install it "
            "(Windows: winget install Gyan.FFmpeg, macOS: brew install ffmpeg, Linux: apt install ffmpeg) "
            "or add its bin folder to your user profile PATH (or ask your agent to add it)."
        )
    playwright_note = (
        "Optional (unslop snapshot.mjs/story.mjs): run `npm install -D playwright && "
        "npx playwright install chromium` in your target project."
    )
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            pw_dir = Path(appdata) / "npm" / "node_modules" / "@playwright" / "cli" / "node_modules"
            if (pw_dir / "playwright-core").is_dir():
                playwright_note = (
                    f"Optional (unslop): found playwright-core at {pw_dir}. Either run "
                    "`npm install -D playwright` in your target project, or set NODE_PATH to that "
                    "folder on your user profile / shell (or ask your agent to configure it)."
                )
    notes.append(playwright_note)
    try:
        from gstack_runtime import _find_bash, _find_bun
    except ImportError:
        return notes
    for label, finder in (("bun", _find_bun), ("bash", _find_bash)):
        if not shutil.which(label):
            found = finder()
            if found:
                notes.append(
                    f"Note (gstack): {label} was found dynamically at {found} (not on PATH). "
                    f"B-flow uses it automatically; optionally add {Path(found).parent} to your "
                    "user profile PATH (or ask your agent to add it) for direct CLI use."
                )
    return notes


def install(home, selected_hosts, host_roots):
    payload = SOURCE / "payload"
    payload_manifest = payload / "payload-manifest.json"
    if payload_manifest.exists():
        inventory = read_json(payload_manifest)
        missing = []
        for item in inventory.get("skills", []):
            if not (payload / "skills" / item["id"] / "SKILL.md").is_file():
                missing.append("skill: " + item["id"])
        for item in inventory.get("agents", []):
            name = item["id"] + ".md"
            if not (payload / "agents" / name).is_file() and not (payload / "egm-upstream" / "agents" / name).is_file():
                missing.append("agent: " + item["id"])
        if missing:
            raise ValueError("Missing required components: " + ", ".join(missing))
    root = home / ".local/share/bflow-framework"
    marker = root / "installed-files.json"
    reject_symlinks(marker, home)
    reject_symlinks(root / "install-report.json", home)
    previous = read_json(marker)
    old = previous.get("files", {})
    old_external = previous.get("external", {})
    registrations = previous.get("registrations", {}).copy()
    python = quote_arg(sys.executable)
    planned = {}
    for directory in ("runtime", "adapters", "hooks"):
        for source in (SOURCE / directory).rglob("*"):
            if source.is_file() and "__pycache__" not in source.parts and source.name != ".DS_Store":
                planned[root / source.relative_to(SOURCE)] = source.read_bytes()
    for source in (SOURCE / "payload" / "egm-upstream").rglob("*"):
        if source.is_symlink():
            raise ValueError(f"Refusing symlink in EGM payload: {source}")
        if source.is_file() and source.name != ".DS_Store":
            planned[root / "egm-upstream" / source.relative_to(SOURCE / "payload" / "egm-upstream")] = source.read_bytes()
    for name in ("manifest.json", "integrations.py", "gstack_runtime.py"):
        source = SOURCE / name
        if source.is_file():
            planned[root / name] = source.read_bytes()
    for path, data in planned.items():
        reject_symlinks(path, home)
        if path.exists() and not path.is_file():
            raise ValueError(f"Refusing to overwrite non-file: {path}")
        if path.is_file() and path.read_bytes() != data:
            rel = str(path.relative_to(root))
            if old.get(rel) != hash_bytes(path.read_bytes()):
                raise ValueError(f"Refusing to overwrite modified file: {path}")
    runtime = root / "runtime/bflow_hook.py"
    skill = ("---\nname: b-flow\ndescription: Run the B-flow development workflow.\n---\n\n"
             "Run the installed runtime from the current project directory.\n\n"
             f"`{python} {quote_arg(runtime)} --handoff` shows integration setup.\n"
             f"`{python} {quote_arg(runtime)} --stage <stage> --workspace <project>` activates a stage.\n"
             f"`{python} {quote_arg(runtime)} --status --workspace <project>` shows progress.\n")
    external = {}
    obsolete = []
    skipped = []
    skill_destinations = [home / ".agents/skills"]
    if "antigravity" in selected_hosts:
        skill_destinations.append(host_roots["antigravity"] / "skills")
    if "opencode" in selected_hosts:
        skill_destinations.append(host_roots["opencode"] / "skills")
    for destination in skill_destinations:
        boundary = home if destination.is_relative_to(home) else next(root for root in host_roots.values() if destination.is_relative_to(root))
        reject_symlinks(destination, boundary)
        skill_dir = destination / "b-flow"
        if skill_already_exists(skill_dir, old_external):
            skipped.append(f"skill b-flow: skipped existing at {skill_dir}")
        else:
            external[skill_dir / "SKILL.md"] = skill.encode()
    major = None
    if "opencode" in selected_hosts:
        opencode_root = host_roots["opencode"]
        opencode_boundary = home if opencode_root.is_relative_to(home) else opencode_root
        reject_symlinks(opencode_root / "plugins", opencode_boundary)
        try:
            from integrations import opencode_major
            major = opencode_major()
        except ImportError:
            major = None
        version = "v1" if major == 1 else "v2"
        template = "opencode.mjs" if version == "v1" else "opencode-v2.ts"
        suffix = "mjs" if version == "v1" else "ts"
        plugin_path = opencode_root / f"plugins/bflow-framework.{suffix}"
        if plugin_already_exists(plugin_path, old_external):
            skipped.append(f"plugin bflow-framework.{suffix}: skipped existing at {plugin_path}")
        else:
            plugin = (SOURCE / "adapters" / template).read_text(encoding="utf-8")
            plugin = plugin.replace("__BFLOW_RUNTIME__", json.dumps(str(runtime))).replace("__BFLOW_PYTHON__", json.dumps(sys.executable))
            external[plugin_path] = plugin.encode()
        old_suffix = "ts" if suffix == "mjs" else "mjs"
        old_plugin = opencode_root / f"plugins/bflow-framework.{old_suffix}"
        if not plugin_already_exists(old_plugin, old_external) and old_plugin.exists():
            obsolete.append(old_plugin)
        command = f"Run `{python} {quote_arg(runtime)} --handoff` and follow its B-flow integration guidance.\n"
        external[host_roots["opencode"] / "commands/b-flow.md"] = command.encode()
        for stage in ("b-preplan", "b-plan", "b-plan-review", "b-implement", "b-test", "b-review-refactor"):
            command = f"Run `{python} {quote_arg(runtime)} --stage {stage} --workspace .` and follow the resulting contract.\n"
            external[host_roots["opencode"] / f"commands/{stage}.md"] = command.encode()
    # Copy complete bundled skill directories so their scripts and references resolve.
    payload = SOURCE / "payload"
    for category in ("skills", "agents"):
        source_root = payload / category
        if not source_root.is_dir():
            continue
        destinations = []
        if category == "skills":
            destinations.append(home / ".agents" / "skills")
        if "opencode" in selected_hosts:
            destinations.append(host_roots["opencode"] / category)
        if "antigravity" in selected_hosts:
            destinations.append(host_roots["antigravity"] / category)
        if category == "skills":
            for skill_source in sorted(source_root.iterdir()):
                if skill_source.is_symlink():
                    raise ValueError(f"Refusing symlink in bundled payload: {skill_source}")
                if not skill_source.is_dir():
                    continue
                for destination in destinations:
                    boundary = home if destination.is_relative_to(home) else next(root for root in host_roots.values() if destination.is_relative_to(root))
                    reject_symlinks(destination, boundary)
                    target_skill_dir = destination / skill_source.name
                    if skill_already_exists(target_skill_dir, old_external):
                        skipped.append(f"skill {skill_source.name}: skipped existing at {target_skill_dir}")
                        continue
                    for source in skill_source.rglob("*"):
                        if source.is_symlink():
                            raise ValueError(f"Refusing symlink in bundled payload: {source}")
                        if not source.is_file() or "__pycache__" in source.parts or source.name == ".DS_Store":
                            continue
                        path = target_skill_dir / source.relative_to(skill_source)
                        if path in external and external[path] != source.read_bytes():
                            raise ValueError(f"Bundled payload conflicts with B-flow: {path}")
                        external[path] = source.read_bytes()
            continue
        for source in source_root.rglob("*"):
            if source.is_symlink():
                raise ValueError(f"Refusing symlink in bundled payload: {source}")
            if not source.is_file() or "__pycache__" in source.parts or source.name == ".DS_Store":
                continue
            for destination in destinations:
                path = destination / source.relative_to(source_root)
                if path in external and external[path] != source.read_bytes():
                    raise ValueError(f"Bundled payload conflicts with B-flow: {path}")
                if "opencode" in selected_hosts and major != 1 and destination == host_roots["opencode"] / "agents":
                    external[path] = opencode_agent(source)
                else:
                    external[path] = source.read_bytes()
    egm_agents = payload / "egm-upstream" / "agents"
    for source in egm_agents.glob("*.md"):
        if source.is_symlink():
            raise ValueError(f"Refusing symlink in EGM agents: {source}")
        extra = f"\n\nEGM upstream resources: {root / 'egm-upstream' / 'upstream'}\n"
        for host in ("opencode", "antigravity"):
            if host in selected_hosts:
                destination = host_roots[host] / "agents" / source.name
                if host == "opencode" and major != 1:
                    data = opencode_agent(source, allow_toolless=True, extra_body=extra)
                else:
                    data = (source.read_text(encoding="utf-8") + extra).encode()
                if destination in external and external[destination] != data:
                    raise ValueError(f"Conflicting bundled agent: {destination}")
                external[destination] = data
    if "codex" in selected_hosts:
        role_sources = list((payload / "agents").glob("*.md")) + list(egm_agents.glob("*.md"))
        for source in role_sources:
            description = f"B-flow {source.stem} role"
            instructions = source.read_text(encoding="utf-8")
            if source.parent == egm_agents:
                instructions += f"\n\nEGM upstream resources: {root / 'egm-upstream' / 'upstream'}\n"
            profile = "developer_instructions = " + json.dumps(instructions, ensure_ascii=False) + "\n"
            external[host_roots["codex"] / "agents" / f"bflow-{source.stem}.toml"] = profile.encode()
    for path, data in external.items():
        boundary = home if path.is_relative_to(home) else next(root for root in host_roots.values() if path.is_relative_to(root))
        reject_symlinks(path, boundary)
        if path.exists() and not path.is_file():
            raise ValueError(f"Refusing to overwrite non-file: {path}")
        if path.is_file() and path.read_bytes() != data and old_external.get(str(path)) != hash_bytes(path.read_bytes()):
            raise ValueError(f"Conflicting existing file: {path}")
    config_plans = {}
    if "codex" in selected_hosts:
        path = host_roots["codex"] / "config.toml"
        reject_symlinks(path, home if path.is_relative_to(home) else host_roots["codex"])
        current = path.read_text(encoding="utf-8") if path.exists() else ""
        existing = tomllib.loads(current).get("agents", {})
        if not isinstance(existing, dict):
            raise ValueError(f"Invalid agents configuration: {path}")
        additions = []
        for source in list((payload / "agents").glob("*.md")) + list(egm_agents.glob("*.md")):
            role = source.stem
            entry = {"description": f"B-flow {role} role", "config_file": f"agents/bflow-{role}.toml"}
            if role in existing and existing[role] != entry:
                raise ValueError(f"Conflicting Codex agent: {role}")
            if role not in existing:
                additions.append(f"[agents.{role}]\ndescription = {json.dumps(entry['description'])}\nconfig_file = {json.dumps(entry['config_file'])}\n")
        if additions:
            updated = current + ("\n\n" if current else "") + "\n".join(additions)
            tomllib.loads(updated)
            config_plans[path] = updated.encode()
    if "codex" in selected_hosts:
        path = host_roots["codex"] / "hooks.json"
        reject_symlinks(path, home if path.is_relative_to(home) else host_roots["codex"])
        config = read_json(path)
        hooks = config.setdefault("hooks", {})
        entries = hooks.setdefault("UserPromptSubmit", [])
        if not isinstance(entries, list):
            raise ValueError(f"Invalid UserPromptSubmit in {path}")
        command = python + " " + quote_arg(root / "adapters/codex.py")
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
        pretool_entry = {"matcher": "^(Bash|shell|local_shell|exec_command|run_command)$", "hooks": [{"type": "command", "command": command, "timeout": 20}]}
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
        command = python + " " + quote_arg(runtime)
        entry = {
            "enabled": True,
            "PreInvocation": [
                {"type": "command", "command": command, "timeout": 15},
                {"type": "command", "command": python + " " + quote_arg(root / "hooks/agent_memory_guard.py"), "timeout": 10},
                {"type": "command", "command": python + " " + quote_arg(root / "hooks/pre_invocation_guard.py"), "timeout": 10},
            ],
            "PreToolUse": [{"matcher": "grep_search|run_command|manage_task|send_command_input", "hooks": [{
                "type": "command", "command": python + " " + quote_arg(root / "adapters/antigravity.py"), "timeout": 15,
            }]}],
        }
        old_entry = registrations.get("antigravity")
        if "b-flow" in config and config["b-flow"] != entry and config["b-flow"] != old_entry:
            raise ValueError(f"Conflicting b-flow registration: {path}")
        config["b-flow"] = entry
        registrations["antigravity"] = entry
        config_plans[path] = encode(config)
    from gstack_runtime import install as install_gstack
    try:
        gstack = install_gstack(home, selected_hosts)
        gstack_line = "gstack runtime: " + str(gstack)
    except ValueError as exc:
        if not str(exc).startswith("An existing gstack installation was preserved:"):
            raise
        gstack_target = home / ".claude" / "skills" / "gstack"
        gstack_line = f"gstack runtime: skipped existing at {gstack_target}"
        skipped.append(gstack_line)
    all_files = {**planned, **external, **config_plans}
    for path, data in all_files.items():
        if not path.is_file() or path.read_bytes() != data:
            write_atomic(path, data)
    for rel, old_hash in old.items():
        stale = root / rel
        if stale not in planned and stale.is_file() and not stale.is_symlink():
            if hash_bytes(stale.read_bytes()) == old_hash:
                stale.unlink()
    for path in obsolete:
        path.unlink()
        old_external.pop(str(path), None)
    write_atomic(marker, encode({
        "files": {str(p.relative_to(root)): hash_bytes(d) for p, d in planned.items()},
        "external": {**old_external, **{str(p): hash_bytes(d) for p, d in external.items()}},
        "registrations": registrations,
    }))
    print("Installed B-flow for " + ", ".join(selected_hosts))
    print(f"Runtime: {runtime}")
    report = ["Registered hosts: " + ", ".join(selected_hosts), "Runtime: " + str(runtime),
              gstack_line,
              "gstack browser: install on first use or run python3 install.py --gstack-browser"]
    report.extend(skipped)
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
    report.extend(tool_setup_notes(selected_hosts))
    write_atomic(root / "install-report.json", encode({"results": report}))
    for line in report:
        print(line)
    print(f"Agent handoff: {python} {quote_arg(runtime)} --handoff")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, help="install into an isolated home directory")
    parser.add_argument("--host", action="append", choices=HOSTS, help="target host (repeatable)")
    parser.add_argument("--gstack-only", action="store_true", help="install or retry only the gstack runtime")
    parser.add_argument("--gstack-browser", action="store_true", help="install or check gstack Chromium")
    args = parser.parse_args()
    home = (args.home or Path.home()).expanduser().resolve()
    isolated = args.home is not None
    codex_env = (os.environ.get("CODEX_HOME") or "").strip()
    xdg_env = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
    roots = {
        "codex": home / ".codex" if isolated else Path(codex_env or (home / ".codex")).expanduser(),
        "opencode": (home / ".config" if isolated else Path(xdg_env or (home / ".config")).expanduser()) / "opencode",
        "antigravity": home / ".gemini/config",
    }
    try:
        if args.gstack_only and args.gstack_browser:
            raise ValueError("Choose either --gstack-only or --gstack-browser")
        if args.gstack_only:
            from gstack_runtime import install as install_gstack
            print(f"gstack runtime: {install_gstack(home, list(dict.fromkeys(args.host or HOSTS)))}")
            return 0
        if args.gstack_browser:
            from gstack_runtime import ensure_browser
            ensure_browser(home)
            return 0
        install(home, list(dict.fromkeys(args.host or HOSTS)), roots)
    except (OSError, ValueError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(f"B-flow installation failed: {exc}. After correcting the cause, rerun the same command.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
