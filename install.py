#!/usr/bin/env python3
"""Install the portable B-flow runtime into user-level host configuration."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib

sys.dont_write_bytecode = True

if sys.version_info < (3, 11):
    sys.exit(
        "B-flow requires Python 3.11 or newer. Upgrade Python first "
        "(Windows: winget install --id Python.Python.3.12, "
        "macOS: brew install python@3.12, Linux: apt-get install -y python3.12) "
        "and rerun install.py with it."
    )

SOURCE = Path(__file__).resolve().parent
HOSTS = ("codex", "opencode", "antigravity")
MIN_BUN_VERSION = (1, 4, 2)
MIN_PYTHON_VERSION = (3, 11, 0)


def encode(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()


def _unique_keys(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise ValueError(f"Duplicate key in JSON: {key}")
        values[key] = value
    return values


def read_json(path):
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_keys)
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
    tools = []
    in_tools = False
    for line in lines:
        stripped = line.strip()
        if line.startswith("tools:"):
            in_tools = True
            continue
        if in_tools:
            if stripped.startswith("- "):
                tools.append(stripped[2:].strip())
            elif stripped and not line[0].isspace():
                in_tools = False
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


def _parse_version(text):
    """Extract a (major, minor, patch) tuple from CLI --version output."""
    match = re.search(r"v?(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    if not match:
        return None
    return tuple(int(part) for part in match.groups("0"))


def _format_version(version):
    return ".".join(map(str, version)) if version else "unknown"


def _get_tool_version(cmd):
    try:
        proc = subprocess.run([cmd, "--version"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return _parse_version(proc.stdout or proc.stderr)


def _windows_registry_path():
    """Read Machine + User PATH from Windows registry without modifying it."""
    if os.name != "nt":
        return ""
    import winreg
    parts = []
    for root, subkey in (
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
        (winreg.HKEY_CURRENT_USER, r"Environment"),
    ):
        try:
            with winreg.OpenKey(root, subkey) as key:
                value, _ = winreg.QueryValueEx(key, "Path")
                if value:
                    parts.append(os.path.expandvars(value))
        except OSError:
            continue
    return os.pathsep.join(parts)


def _find_tool(name, extra_finder=None):
    """Find a CLI on PATH, dynamic fallback locations, or Windows registry PATH."""
    if extra_finder:
        found = extra_finder()
        if found:
            return found
    found = shutil.which(name)
    if found:
        return found
    if os.name == "nt":
        reg_path = _windows_registry_path()
        if reg_path:
            return shutil.which(name, path=reg_path)
    return None


def _get_finders():
    try:
        from gstack_runtime import _find_bash, _find_bun
        return _find_bun, _find_bash
    except ImportError:
        return (lambda: shutil.which("bun")), (lambda: shutil.which("bash"))


def _pick_cmd(candidates):
    for cmd in candidates:
        if shutil.which(cmd[0]):
            if cmd[0] == "apt-get" and os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() != 0:
                if shutil.which("sudo"):
                    return ["sudo", "-n", *cmd]
                continue
            return cmd
    return None


def _tool_specs():
    find_bun, find_bash = _get_finders()
    return [
        {
            "name": "git",
            "required": True,
            "min_version": None,
            "finder": lambda: shutil.which("git"),
            "install": [
                ["winget", "install", "--id", "Git.Git", "-e", "--accept-package-agreements", "--accept-source-agreements"],
                ["brew", "install", "git"],
                ["apt-get", "install", "-y", "git"],
            ],
            "upgrade": [
                ["winget", "upgrade", "--id", "Git.Git", "-e", "--accept-package-agreements", "--accept-source-agreements"],
                ["brew", "upgrade", "git"],
                ["apt-get", "install", "-y", "git"],
            ],
        },
        {
            "name": "bash",
            "required": True,
            "min_version": None,
            "finder": find_bash,
            "install": [
                ["winget", "install", "--id", "Git.Git", "-e", "--accept-package-agreements", "--accept-source-agreements"],
                ["apt-get", "install", "-y", "bash"],
            ],
            "upgrade": [],
        },
        {
            "name": "bun",
            "required": True,
            "min_version": MIN_BUN_VERSION,
            "finder": find_bun,
            "hint": "https://bun.sh/docs/installation (Linux/macOS: brew install oven-sh/bun/bun or official installer)",
            "install": [
                ["winget", "install", "--id", "Oven-sh.Bun", "-e", "--accept-package-agreements", "--accept-source-agreements"],
                ["brew", "install", "oven-sh/bun/bun"],
            ],
            "upgrade": [
                ["winget", "upgrade", "--id", "Oven-sh.Bun", "-e", "--accept-package-agreements", "--accept-source-agreements"],
                ["brew", "upgrade", "oven-sh/bun/bun"],
            ],
        },
        {
            "name": "node",
            "required": False,
            "min_version": None,
            "finder": lambda: shutil.which("node"),
            "install": [
                ["winget", "install", "--id", "OpenJS.NodeJS.LTS", "-e", "--accept-package-agreements", "--accept-source-agreements"],
                ["brew", "install", "node"],
                ["apt-get", "install", "-y", "nodejs"],
            ],
            "upgrade": [
                ["winget", "upgrade", "--id", "OpenJS.NodeJS.LTS", "-e", "--accept-package-agreements", "--accept-source-agreements"],
                ["brew", "upgrade", "node"],
                ["apt-get", "install", "-y", "nodejs"],
            ],
        },
        {
            "name": "jq",
            "required": False,
            "min_version": None,
            "finder": lambda: shutil.which("jq"),
            "install": [
                ["winget", "install", "--id", "jqlang.jq", "-e", "--accept-package-agreements", "--accept-source-agreements"],
                ["brew", "install", "jq"],
                ["apt-get", "install", "-y", "jq"],
            ],
            "upgrade": [
                ["winget", "upgrade", "--id", "jqlang.jq", "-e", "--accept-package-agreements", "--accept-source-agreements"],
                ["brew", "upgrade", "jq"],
                ["apt-get", "install", "-y", "jq"],
            ],
        },
        {
            "name": "ffmpeg",
            "required": False,
            "min_version": None,
            "finder": lambda: shutil.which("ffmpeg"),
            "install": [
                ["winget", "install", "--id", "Gyan.FFmpeg", "-e", "--accept-package-agreements", "--accept-source-agreements"],
                ["brew", "install", "ffmpeg"],
                ["apt-get", "install", "-y", "ffmpeg"],
            ],
            "upgrade": [
                ["winget", "upgrade", "--id", "Gyan.FFmpeg", "-e", "--accept-package-agreements", "--accept-source-agreements"],
                ["brew", "upgrade", "ffmpeg"],
                ["apt-get", "install", "-y", "ffmpeg"],
            ],
        },
        {
            "name": "betterleaks",
            "required": False,
            "min_version": None,
            "finder": lambda: shutil.which("betterleaks"),
            "hint": "https://github.com/betterleaks/betterleaks#installation (brew install betterleaks or release binary)",
            "install": [
                ["winget", "install", "--id", "Betterleaks.Betterleaks", "-e", "--accept-package-agreements", "--accept-source-agreements"],
                ["brew", "install", "betterleaks"],
            ],
            "upgrade": [
                ["winget", "upgrade", "--id", "Betterleaks.Betterleaks", "-e", "--accept-package-agreements", "--accept-source-agreements"],
                ["brew", "upgrade", "betterleaks"],
            ],
        },
        {
            "name": "code-review-graph",
            "required": False,
            "min_version": None,
            "finder": lambda: shutil.which("code-review-graph"),
            "install": [
                ["uv", "tool", "install", "code-review-graph"],
                [sys.executable, "-m", "pip", "install", "--user", "code-review-graph"],
            ],
            "upgrade": [
                ["uv", "tool", "upgrade", "code-review-graph"],
                [sys.executable, "-m", "pip", "install", "--user", "--upgrade", "code-review-graph"],
            ],
        },
        {
            # PyPI package name is `graphifyy`, which installs the `graphify` CLI.
            "name": "graphify",
            "required": False,
            "min_version": None,
            "finder": lambda: shutil.which("graphify"),
            "install": [
                ["uv", "tool", "install", "graphifyy"],
                [sys.executable, "-m", "pip", "install", "--user", "graphifyy"],
            ],
            "upgrade": [
                ["uv", "tool", "upgrade", "graphifyy"],
                [sys.executable, "-m", "pip", "install", "--user", "--upgrade", "graphifyy"],
            ],
        },
    ]


def _add_to_process_path(tool_path):
    """Expose a found/installed tool inside this installer process only (never edits user PATH)."""
    parent = str(Path(tool_path).parent)
    current = os.environ.get("PATH", "")
    parts = current.split(os.pathsep) if current else []
    if parent and parent not in parts:
        os.environ["PATH"] = os.pathsep.join([parent, *parts])


def tool_setup_notes(selected_hosts):
    """Return dynamic setup hints for optional host/skill tools without changing user PATH."""
    notes = []
    if "codex" in selected_hosts and not _find_tool("codex"):
        notes.append(
            "Optional (Codex): codex CLI not found on PATH. Install it "
            "(e.g. npm install -g @openai/codex) or add its bin folder to your user profile PATH "
            "(or ask your agent to add it) before testing Codex host discovery."
        )
    if not _find_tool("jq"):
        notes.append(
            "Optional (git-guardrails): jq not found on PATH. The git-guardrails shell scripts "
            "block commands until jq is installed (Windows: winget install jqlang.jq, "
            "macOS: brew install jq, Linux: apt install jq)."
        )
    elif not shutil.which("jq"):
        found = _find_tool("jq")
        notes.append(
            f"Note (git-guardrails): jq is installed at {found} (not yet on this shell's PATH). "
            "Restart your terminal to pick it up."
        )
    if not _find_tool("ffmpeg"):
        notes.append(
            "Optional (unslop story.mjs): ffmpeg not found on PATH. Install it "
            "(Windows: winget install Gyan.FFmpeg, macOS: brew install ffmpeg, Linux: apt install ffmpeg) "
            "or add its bin folder to your user profile PATH (or ask your agent to add it)."
        )
    elif not shutil.which("ffmpeg"):
        found = _find_tool("ffmpeg")
        notes.append(
            f"Note (unslop story.mjs): ffmpeg is installed at {found} (not yet on this shell's PATH). "
            "Restart your terminal to pick it up."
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
    find_bun, find_bash = _get_finders()
    for label, finder in (("bun", find_bun), ("bash", find_bash)):
        if not shutil.which(label):
            found = finder()
            if found:
                notes.append(
                    f"Note (gstack): {label} was found dynamically at {found} (not on PATH). "
                    f"B-flow uses it automatically; optionally add {Path(found).parent} to your "
                    "user profile PATH (or ask your agent to add it) for direct CLI use."
                )
    return notes


def ensure_tools(specs=None):
    """Install missing tools and upgrade tools below their required version.

    Never edits permanent user/system PATH; newly found tools are added only
    to this installer process's PATH so gstack and MCP registration see them.
    """
    results = []
    for spec in (specs if specs is not None else _tool_specs()):
        name = spec["name"]
        min_ver = spec["min_version"]
        existing = _find_tool(name, spec["finder"])
        if existing:
            _add_to_process_path(existing)
            if not min_ver:
                results.append(f"tool {name}: already available ({existing})")
                continue
            current_ver = _get_tool_version(existing)
            if current_ver is not None and current_ver >= min_ver:
                results.append(f"tool {name}: {_format_version(current_ver)} >= {_format_version(min_ver)} ({existing})")
                continue
            upgrade_cmds = []
            if name == "bun":
                upgrade_cmds.append([existing, "upgrade"])
            pm_upgrade = _pick_cmd(spec["upgrade"])
            if pm_upgrade:
                upgrade_cmds.append(pm_upgrade)
            if not upgrade_cmds:
                hint = f" ({spec['hint']})" if spec.get("hint") else ""
                msg = (
                    f"tool {name}: {_format_version(current_ver)} < {_format_version(min_ver)} "
                    f"(no supported package manager found to upgrade){hint}"
                )
                results.append(msg)
                continue
            upgraded = False
            last_error = None
            last_ver = current_ver
            last_cmd = upgrade_cmds[0]
            for upgrade_cmd in upgrade_cmds:
                last_cmd = upgrade_cmd
                print(f"Upgrading {name} ({_format_version(current_ver)} -> >= {_format_version(min_ver)}): {' '.join(upgrade_cmd)}")
                try:
                    subprocess.run(upgrade_cmd, check=True, timeout=600)
                    refreshed = _find_tool(name, spec["finder"]) or existing
                    _add_to_process_path(refreshed)
                    last_ver = _get_tool_version(refreshed)
                    if last_ver is not None and last_ver >= min_ver:
                        results.append(f"tool {name}: upgraded to {_format_version(last_ver)} ({refreshed})")
                        upgraded = True
                        break
                    last_error = f"still {_format_version(last_ver)} < {_format_version(min_ver)} after upgrade"
                except (OSError, subprocess.SubprocessError) as exc:
                    last_error = str(exc)
            if not upgraded:
                results.append(f"tool {name}: upgrade failed via {last_cmd[0]} ({last_error})")
            continue

        cmd = _pick_cmd(spec["install"])
        if not cmd:
            hint = f"; see {spec['hint']}" if spec.get("hint") else "; install manually"
            results.append(f"tool {name}: missing (no supported package manager found{hint})")
            continue
        print(f"Installing {name}: {' '.join(cmd)}")
        try:
            subprocess.run(cmd, check=True, timeout=600)
        except (OSError, subprocess.SubprocessError) as exc:
            results.append(f"tool {name}: install failed via {cmd[0]} ({exc})")
            continue
        installed = _find_tool(name, spec["finder"])
        if installed:
            _add_to_process_path(installed)
        if not installed:
            results.append(f"tool {name}: installed via {cmd[0]} (restart terminal if not yet visible)")
        elif min_ver:
            new_ver = _get_tool_version(installed)
            if new_ver is not None and new_ver >= min_ver:
                results.append(f"tool {name}: installed {_format_version(new_ver)} via {cmd[0]} ({installed})")
            else:
                results.append(
                    f"tool {name}: installed {_format_version(new_ver)} via {cmd[0]}, "
                    f"but requires >= {_format_version(min_ver)}"
                )
        else:
            results.append(f"tool {name}: installed via {cmd[0]} ({installed})")
    return results


def check_installation(home, selected_hosts, host_roots):
    """Verify installed B-flow runtime, host registrations, gstack, and optional tools."""
    root = home / ".local/share/bflow-framework"
    runtime = root / "runtime/bflow_hook.py"
    ok = True
    lines = []

    if runtime.is_file():
        drift = []
        for directory in ("runtime", "adapters", "hooks"):
            for source in (SOURCE / directory).rglob("*"):
                if source.is_file() and "__pycache__" not in source.parts and source.name != ".DS_Store":
                    target = root / source.relative_to(SOURCE)
                    if not target.is_file() or target.read_bytes() != source.read_bytes():
                        drift.append(str(source.relative_to(SOURCE)))
        for name in ("manifest.json", "integrations.py", "gstack_runtime.py"):
            source = SOURCE / name
            target = root / name
            if source.is_file() and (not target.is_file() or target.read_bytes() != source.read_bytes()):
                drift.append(name)
        if drift:
            ok = False
            lines.append(f"DRIFT runtime: {len(drift)} file(s) differ from repo ({', '.join(sorted(drift)[:5])})")
        else:
            lines.append(f"OK runtime: {runtime} (matches repo)")
    else:
        ok = False
        lines.append(f"MISSING runtime: {runtime}")

    for host in selected_hosts:
        if host == "codex":
            hooks_file = host_roots["codex"] / "hooks.json"
            cfg_file = host_roots["codex"] / "config.toml"
            has_hook = False
            if hooks_file.is_file():
                try:
                    hook_text = hooks_file.read_text(encoding="utf-8-sig")
                    has_hook = "adapters" in hook_text and "codex.py" in hook_text
                except OSError:
                    has_hook = False
            has_cfg = False
            if cfg_file.is_file():
                try:
                    parsed_cfg = tomllib.loads(cfg_file.read_text(encoding="utf-8-sig"))
                    has_cfg = isinstance(parsed_cfg.get("agents"), dict) and bool(parsed_cfg["agents"])
                except (OSError, tomllib.TOMLDecodeError):
                    has_cfg = False
            if has_hook and has_cfg:
                lines.append(f"OK host codex: {cfg_file} & {hooks_file}")
            else:
                ok = False
                lines.append(f"MISSING host codex: config={has_cfg} hooks={has_hook}")
        elif host == "opencode":
            p_dir = host_roots["opencode"] / "plugins"
            has_plugin = (p_dir / "bflow-framework.ts").is_file() or (p_dir / "bflow-framework.mjs").is_file()
            has_cmd = (host_roots["opencode"] / "commands" / "b-flow.md").is_file()
            if has_plugin and has_cmd:
                lines.append(f"OK host opencode: plugin & commands in {host_roots['opencode']}")
            else:
                ok = False
                lines.append(f"MISSING host opencode: plugin={has_plugin} commands={has_cmd}")
        elif host == "antigravity":
            hooks_file = host_roots["antigravity"] / "hooks.json"
            has_bflow = False
            if hooks_file.is_file():
                try:
                    has_bflow = "b-flow" in read_json(hooks_file)
                except (OSError, ValueError, json.JSONDecodeError):
                    has_bflow = False
            if has_bflow:
                lines.append(f"OK host antigravity: {hooks_file}")
            else:
                ok = False
                lines.append(f"MISSING host antigravity: {hooks_file}")

    from gstack_runtime import _find_bash, _find_bun, _has_required_runtime
    gstack_dir = home / ".claude" / "skills" / "gstack"
    if _has_required_runtime(gstack_dir):
        lines.append(f"OK gstack: {gstack_dir}")
    else:
        ok = False
        lines.append(f"MISSING gstack runtime: {gstack_dir} (run python install.py --gstack-only)")

    find_bun, find_bash = _get_finders()
    py_ver = sys.version_info[:3]
    lines.append(
        f"{'OK' if py_ver >= MIN_PYTHON_VERSION else 'OUTDATED'} tool python: "
        f"{_format_version(py_ver)} (requires >= {_format_version(MIN_PYTHON_VERSION)})"
    )
    if py_ver < MIN_PYTHON_VERSION:
        ok = False
    for label, finder, min_ver in (
        ("git", lambda: shutil.which("git"), None),
        ("bun", find_bun, MIN_BUN_VERSION),
        ("bash", find_bash, None),
        ("node", lambda: shutil.which("node"), None),
        ("ffmpeg", lambda: shutil.which("ffmpeg"), None),
        ("jq", lambda: shutil.which("jq"), None),
        ("betterleaks", lambda: shutil.which("betterleaks"), None),
        ("code-review-graph", lambda: shutil.which("code-review-graph"), None),
        ("graphify", lambda: shutil.which("graphify"), None),
        ("codex", lambda: shutil.which("codex"), None),
        ("opencode", lambda: shutil.which("opencode"), None),
    ):
        found = _find_tool(label, finder)
        if not found:
            lines.append(f"MISSING tool {label}: not found")
            continue
        ver = _get_tool_version(found) if min_ver else None
        in_shell = bool(shutil.which(label))
        suffix = "" if in_shell else " (not in current shell PATH)"
        if min_ver and (ver is None or ver < min_ver):
            ok = False
            lines.append(
                f"OUTDATED tool {label}: {_format_version(ver)} < {_format_version(min_ver)} ({found}){suffix}"
            )
        elif min_ver:
            lines.append(
                f"OK tool {label}: {_format_version(ver)} >= {_format_version(min_ver)} ({found}){suffix}"
            )
        else:
            lines.append(f"OK tool {label}: {found}{suffix}")

    lines.append("NOTE manual steps: complete context7 OAuth login, sign into Codex/CodeRabbit if used, and review Codex hook trust prompts.")
    for line in lines:
        print(line)
    return 0 if ok else 1


def install(home, selected_hosts, host_roots, *, with_browser=False, with_tools=False):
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
        current = path.read_text(encoding="utf-8-sig") if path.exists() else ""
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
    tool_results = []
    if with_tools:
        tool_results = ensure_tools()
    from gstack_runtime import install as install_gstack
    try:
        gstack = install_gstack(home, selected_hosts)
        gstack_line = "gstack runtime: " + str(gstack)
    except ValueError as exc:
        if not str(exc).startswith("An existing gstack installation was preserved:"):
            raise
        gstack_target = home / ".claude" / "skills" / "gstack"
        gstack_line = f"gstack runtime: skipped existing at {gstack_target}"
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
    browser_line = "gstack browser: install on first use or run python3 install.py --gstack-browser"
    browser_failed = False
    if with_browser:
        from gstack_runtime import ensure_browser
        try:
            ensure_browser(home)
            browser_line = "gstack browser: ready"
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            browser_failed = True
            browser_line = f"gstack browser: failed ({exc})"
    required_tools = {spec["name"] for spec in _tool_specs() if spec.get("required")}
    failed_required = [
        line for line in tool_results
        if any(line.startswith(f"tool {name}: ") for name in required_tools)
        and any(marker in line for marker in ("missing", "failed", "but requires >=", " < "))
    ]
    report = ["Registered hosts: " + ", ".join(selected_hosts), "Runtime: " + str(runtime),
              gstack_line,
              browser_line]
    report.extend(skipped)
    report.extend(tool_results)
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
    if failed_required or browser_failed:
        problems = [*failed_required]
        if browser_failed:
            problems.append(browser_line)
        raise ValueError("One or more required steps failed: " + "; ".join(problems))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, help="install into an isolated home directory")
    parser.add_argument("--host", action="append", choices=HOSTS, help="target host (repeatable)")
    parser.add_argument("--gstack-only", action="store_true", help="install or retry only the gstack runtime")
    parser.add_argument("--gstack-browser", action="store_true", help="install or check gstack Chromium")
    parser.add_argument("--with-browser", action="store_true", help="also install or check gstack Chromium during install")
    parser.add_argument("--with-tools", action="store_true", help="install missing or outdated CLI dependencies (enabled by default without --home)")
    parser.add_argument("--no-tools", action="store_true", help="skip automatic install/upgrade of CLI dependencies")
    parser.add_argument("--check", action="store_true", help="verify installed runtime, host configs, gstack, and optional tools")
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
        selected = list(dict.fromkeys(args.host or HOSTS))
        if args.check:
            return check_installation(home, selected, roots)
        if args.gstack_only and args.gstack_browser:
            raise ValueError("Choose either --gstack-only or --gstack-browser")
        if args.with_tools and args.no_tools:
            raise ValueError("Choose either --with-tools or --no-tools")
        if args.gstack_only:
            from gstack_runtime import install as install_gstack
            print(f"gstack runtime: {install_gstack(home, selected)}")
            return 0
        if args.gstack_browser:
            from gstack_runtime import ensure_browser
            ensure_browser(home)
            return 0
        manage_tools = args.with_tools or (not isolated and not args.no_tools)
        install(home, selected, roots, with_browser=args.with_browser, with_tools=manage_tools)
    except (OSError, ValueError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(f"B-flow installation failed: {exc}. After correcting the cause, rerun the same command.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
