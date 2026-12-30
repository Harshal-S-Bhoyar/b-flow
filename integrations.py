"""Register public MCP dependencies without replacing existing user entries."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path


CONTEXT7_URL = "https://mcp.context7.com/mcp/oauth"
MCP_ALIASES = {
    "context7": ("context7_context7",),
    "code-review-graph": ("code_review_graph",),
}


def configure_integrations(home, selected_hosts, install_root, *, host_roots=None):
    roots = host_roots or {
        "codex": home / ".codex",
        "opencode": home / ".config" / "opencode",
        "antigravity": home / ".gemini" / "config",
    }
    report = []
    graph_command = None
    if graph := shutil.which("code-review-graph"):
        graph_command = [graph, "serve"]
    elif uvx := shutil.which("uvx"):
        graph_command = [uvx, "code-review-graph", "serve"]
    for host in selected_hosts:
        root = roots[host]
        try:
            if host == "codex":
                results = configure_codex(root / "config.toml", graph_command)
            elif host == "opencode":
                results = configure_opencode(root, graph_command)
            else:
                results = configure_antigravity(root / "mcp_config.json", graph_command)
            report.extend(f"{host}: {result}" for result in results)
        except (OSError, ValueError) as error:
            report.append(f"{host}: public MCP setup deferred ({error})")
    if not graph_command:
        report.append("code-review-graph: install code-review-graph or uvx, then rerun this installer")
    return report


def read_config(path):
    if path.is_symlink():
        raise ValueError(f"{path.name} is a symlink; add the MCP entries manually")
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def write_config(path, previous, contents):
    if contents == previous:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if previous is None:
        # Exclusive create avoids overwriting a file created concurrently without requiring os.link.
        with path.open("xb") as handle:
            handle.write(contents)
        return
    file = tempfile.NamedTemporaryFile(dir=path.parent, mode="wb", delete=False)
    temporary = Path(file.name)
    try:
        with file:
            file.write(contents)
        if read_config(path) != previous:
            raise ValueError(f"{path.name} changed during setup; run the installer again")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def additions_for(existing, desired, extra_existing=None):
    if not isinstance(existing, dict):
        raise ValueError("existing MCP entries are not in a recognized object")
    additions = {}
    results = []
    for name, definition in desired.items():
        candidates = (name, *MCP_ALIASES.get(name, ()))
        configured = next((key for key in candidates if key in existing), None)
        if configured is None and isinstance(extra_existing, dict):
            configured = next((key for key in candidates if key in extra_existing), None)
        if configured is None:
            additions[name] = definition
            results.append(f"{name} MCP registered")
        elif configured in existing and existing[configured] == definition:
            results.append(f"{name} MCP already registered; skipped")
        else:
            results.append(f"{name} MCP uses existing {configured} registration; skipped")
    return additions, results


def configure_codex(path, graph_command):
    previous = read_config(path)
    contents = (previous or b"").decode("utf-8-sig")
    config = tomllib.loads(contents)
    desired = {"context7": {"url": CONTEXT7_URL}}
    if graph_command:
        desired["code-review-graph"] = {"command": graph_command[0], "args": graph_command[1:]}
    additions, results = additions_for(config.get("mcp_servers", {}), desired)
    if additions:
        lines = []
        for name, definition in additions.items():
            lines.append(f"[mcp_servers.{name}]")
            lines.extend(f"{key} = {json.dumps(value)}" for key, value in definition.items())
            lines.append("")
        updated_text = contents + ("\n\n" if contents else "") + "\n".join(lines)
        try:
            tomllib.loads(updated_text)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(
                "config.toml defines mcp_servers in a format that cannot be appended "
                f"(e.g. inline table); add MCP entries manually ({exc})"
            ) from None
        write_config(path, previous, updated_text.encode("utf-8"))
    return results


def unique_keys(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise ValueError("existing JSON has duplicate keys")
        values[key] = value
    return values


def _strip_jsonc(text):
    """Strip // comments, /* */ comments, and trailing commas outside JSON strings."""
    no_comments = []
    i = 0
    n = len(text)
    in_str = False
    escaped = False
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_str:
            no_comments.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            no_comments.append(ch)
            i += 1
            continue
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        no_comments.append(ch)
        i += 1
    cleaned = "".join(no_comments)
    out = []
    i = 0
    n = len(cleaned)
    in_str = False
    escaped = False
    while i < n:
        ch = cleaned[i]
        if in_str:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == ",":
            j = i + 1
            while j < n and cleaned[j] in " \t\r\n":
                j += 1
            if j < n and cleaned[j] in "}]":
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def read_json(path):
    previous = read_config(path)
    if previous is None:
        return previous, {}
    text = previous.decode("utf-8-sig")
    if path.suffix.lower() == ".jsonc":
        text = _strip_jsonc(text)
    try:
        config = json.loads(text, object_pairs_hook=unique_keys)
    except json.JSONDecodeError:
        raise ValueError(f"{path.name} is not plain JSON; add MCP entries using the agent") from None
    if not isinstance(config, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return previous, config


def update_json(path, previous, config, existing, desired, extra_existing=None):
    additions, results = additions_for(existing, desired, extra_existing=extra_existing)
    if additions:
        existing.update(additions)
        # ponytail: stdlib json.dumps strips comments on .jsonc rewrite; only runs when adding missing keys.
        write_config(path, previous, (json.dumps(config, indent=2, allow_nan=False) + "\n").encode())
    return results


def configure_antigravity(path, graph_command):
    previous, config = read_json(path)
    desired = {"context7": {"serverUrl": CONTEXT7_URL}}
    if graph_command:
        desired["code-review-graph"] = {"command": graph_command[0], "args": graph_command[1:]}
    return update_json(path, previous, config, config.setdefault("mcpServers", {}), desired)


def opencode_major():
    command = shutil.which("opencode")
    if not command:
        return None
    with tempfile.TemporaryDirectory(prefix="bflow-opencode-") as directory:
        profile = Path(directory)
        env = {name: os.environ[name] for name in ("PATH", "SystemRoot", "WINDIR", "PATHEXT", "COMSPEC", "ComSpec") if name in os.environ}
        env.update({
            "HOME": directory,
            "USERPROFILE": directory,
            "APPDATA": directory,
            "LOCALAPPDATA": directory,
            "XDG_CONFIG_HOME": str(profile / "config"),
            "XDG_CACHE_HOME": str(profile / "cache"),
            "XDG_DATA_HOME": str(profile / "data"),
            "XDG_STATE_HOME": str(profile / "state"),
            "TMPDIR": directory,
            "TEMP": directory,
            "TMP": directory,
            "OPENCODE_DISABLE_AUTOUPDATE": "1",
            "OPENCODE_DISABLE_DEFAULT_PLUGINS": "1",
        })
        try:
            version = subprocess.run(
                [command, "--version"], check=True, capture_output=True, text=True,
                cwd=directory, env=env, timeout=5,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return None
    match = re.search(r"(?m)^(?:opencode[ \t]+)?v?(\d+)\.\d+\.\d+", version)
    if match:
        return int(match[1])
    return None


def configure_opencode(root, graph_command):
    path = root / "opencode.json"
    jsonc = root / "opencode.jsonc"
    if jsonc.exists() or jsonc.is_symlink():
        if path.exists() or path.is_symlink():
            raise ValueError("both OpenCode config files exist; add MCP entries using the agent")
        path = jsonc
    previous, config = read_json(path)
    mcp = config.setdefault("mcp", {})
    if not isinstance(mcp, dict):
        raise ValueError("existing OpenCode MCP configuration is not an object")
    version = opencode_major()
    desired = {"context7": {"type": "remote", "url": CONTEXT7_URL}}
    if graph_command:
        desired["code-review-graph"] = {"type": "local", "command": graph_command}
    if version is None or version >= 2:
        servers = mcp["servers"] if "servers" in mcp else {}
        if not isinstance(servers, dict):
            raise ValueError("existing OpenCode MCP servers configuration is not an object")
        additions, results = additions_for(servers, desired, extra_existing=mcp)
        if additions:
            target = mcp.setdefault("servers", {})
            target.update(additions)
            write_config(path, previous, (json.dumps(config, indent=2, allow_nan=False) + "\n").encode())
        return results
    extra = mcp.get("servers") if isinstance(mcp.get("servers"), dict) else None
    return update_json(path, previous, config, mcp, desired, extra_existing=extra)
