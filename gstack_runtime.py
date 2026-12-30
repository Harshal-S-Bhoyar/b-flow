"""Install a pinned gstack runtime in a user profile without replacing existing data."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

REVISION = "098b986fa10f26f13cadeae7156e3aebac7c6a06"
URL = "https://github.com/garrytan/gstack.git"
MIN_BUN_VERSION = (1, 4, 2)
HOST_MAP = {"codex": "codex", "opencode": "opencode", "antigravity": "agy"}
WINDOWS_ENV_KEYS = (
    "PATH", "SYSTEMROOT", "SystemRoot", "WINDIR", "APPDATA", "LOCALAPPDATA",
    "TEMP", "TMP", "PATHEXT", "COMSPEC", "ComSpec", "ProgramFiles", "ProgramFiles(x86)",
)
# ponytail: verify full helper list against live gstack checkout; gstack-qa calls these helpers.
REQUIRED_HELPERS = (
    "bin/gstack-skill-start",
    "bin/gstack-skill-end",
    "bin/gstack-config",
    "bin/gstack-paths",
    "bin/gstack-slug",
    "bin/gstack-context-recovery",
    "bin/gstack-decision-log",
    "bin/gstack-decision-search",
    "bin/gstack-learnings-log",
    "bin/gstack-learnings-search",
    "bin/gstack-question-log",
    "bin/gstack-question-preference",
    "bin/gstack-qa-deadline",
    "bin/gstack-qa-evidence",
    "bin/gstack-egress-lib.sh",
)


def _has_required_runtime(target: Path) -> bool:
    helpers_ok = all((target / rel).is_file() for rel in REQUIRED_HELPERS)
    browse_ok = (target / "browse" / "dist" / "browse").is_file() or (target / "browse" / "dist" / "browse.exe").is_file()
    return helpers_ok and browse_ok


def _read_marker(marker: Path) -> tuple[str, set[str]]:
    lines = marker.read_text(encoding="utf-8").splitlines()
    rev = lines[0].strip() if lines else ""
    recorded_hosts = set()
    for line in lines[1:]:
        if line.startswith("hosts="):
            recorded_hosts = {h.strip() for h in line[len("hosts="):].split(",") if h.strip()}
    return rev, recorded_hosts


def _find_bun() -> str | None:
    found = shutil.which("bun")
    if found:
        return found
    name = "bun.exe" if os.name == "nt" else "bun"
    candidate = Path.home() / ".bun" / "bin" / name
    return str(candidate) if candidate.is_file() else None


def _find_bash() -> str | None:
    found = shutil.which("bash")
    if found:
        return found
    if os.name == "nt":
        candidates = []
        git_bin = shutil.which("git")
        if git_bin:
            git_root = Path(git_bin).resolve().parents[1]
            candidates.append(git_root / "bin" / "bash.exe")
            candidates.append(git_root / "usr" / "bin" / "bash.exe")
        for env_key, rel in (
            ("ProgramFiles", Path("Git") / "bin" / "bash.exe"),
            ("ProgramFiles(x86)", Path("Git") / "bin" / "bash.exe"),
            ("LOCALAPPDATA", Path("Programs") / "Git" / "bin" / "bash.exe"),
        ):
            base = os.environ.get(env_key)
            if base:
                candidates.append(Path(base) / rel)
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
    return None


def _parse_version(text: str) -> tuple[int, ...] | None:
    match = re.search(r"v?(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    if not match:
        return None
    return tuple(int(part) for part in match.groups("0"))


def _get_bun_version(bun_bin: str) -> tuple[int, ...] | None:
    try:
        proc = subprocess.run([bun_bin, "--version"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return _parse_version(proc.stdout or proc.stderr)


def _prepend_tool_dirs(env: dict[str, str], *tool_paths: str) -> None:
    extra = []
    for tool in tool_paths:
        parent = str(Path(tool).parent)
        if parent and parent not in extra:
            extra.append(parent)
    if extra:
        existing = env.get("PATH", "")
        env["PATH"] = os.pathsep.join([*extra, existing]) if existing else os.pathsep.join(extra)


def install(home: Path, hosts: list[str]) -> Path:
    if not hosts:
        raise ValueError("Select at least one host for gstack")
    mapped_hosts = list(dict.fromkeys(HOST_MAP[h] for h in hosts))
    target = home / ".claude" / "skills" / "gstack"
    for item in (target, *target.parents):
        if item.is_symlink():
            raise ValueError(f"gstack path contains a symlink: {item}")
        if item == home:
            break
    if target.exists():
        marker = target / ".bflow-gstack-revision"
        if not marker.is_symlink() and marker.is_file():
            rev, recorded_hosts = _read_marker(marker)
            if rev == REVISION and set(mapped_hosts) <= recorded_hosts and _has_required_runtime(target):
                return target
        raise ValueError(f"An existing gstack installation was preserved: {target}")
    git_bin = shutil.which("git")
    bun_bin = _find_bun()
    bash_bin = _find_bash()
    if not git_bin or not bun_bin or not bash_bin:
        raise ValueError("gstack requires Git, Bun >= 1.4.2, and Bash")
    bun_version = _get_bun_version(bun_bin)
    if bun_version is None or bun_version < MIN_BUN_VERSION:
        found = ".".join(map(str, bun_version)) if bun_version else "unknown"
        req = ".".join(map(str, MIN_BUN_VERSION))
        raise ValueError(f"gstack requires Bun >= {req}, found {found} ({bun_bin})")
    # Isolate the upstream setup's generated host configuration from real user settings.
    with tempfile.TemporaryDirectory(prefix="bflow-gstack-") as directory:
        profile = Path(directory)
        checkout = profile / ".claude" / "skills" / "gstack"
        checkout.parent.mkdir(parents=True)
        env = {k: os.environ[k] for k in WINDOWS_ENV_KEYS if k in os.environ}
        _prepend_tool_dirs(env, git_bin, bun_bin, bash_bin)
        env.update(HOME=directory, USERPROFILE=directory, XDG_CONFIG_HOME=str(profile / ".config"),
                   XDG_DATA_HOME=str(profile / ".local/share"), XDG_CACHE_HOME=str(profile / ".cache"),
                   XDG_STATE_HOME=str(profile / ".local/state"), CODEX_HOME=str(profile / ".codex"),
                   LANG="C", LC_ALL="C", CI="1", GSTACK_TELEMETRY="off")
        subprocess.run([git_bin, "init", str(checkout)], env=env, check=True, timeout=30)
        subprocess.run([git_bin, "fetch", "--depth", "1", URL, REVISION], cwd=checkout, env=env, check=True, timeout=300)
        subprocess.run([git_bin, "checkout", "--detach", REVISION], cwd=checkout, env=env, check=True, timeout=60)
        result = subprocess.run([git_bin, "rev-parse", "HEAD"], cwd=checkout, env=env, check=True, capture_output=True, text=True, timeout=10)
        if result.stdout.strip() != REVISION:
            raise ValueError("Downloaded gstack revision does not match pinned revision")
        for host in mapped_hosts:
            subprocess.run([bash_bin, "setup", "--host", host, "--no-browser"], cwd=checkout, env=env, check=True, timeout=600)
        if not _has_required_runtime(checkout):
            missing = [rel for rel in REQUIRED_HELPERS if not (checkout / rel).is_file()]
            if not (checkout / "browse" / "dist" / "browse").is_file() and not (checkout / "browse" / "dist" / "browse.exe").is_file():
                missing.append("browse/dist/browse(.exe)")
            raise ValueError(f"gstack setup did not produce required helpers: {', '.join(missing)}")
        # Runtime paths are anchored by the user's existing skill instructions.
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".bflow-gstack-", dir=target.parent) as staged:
            staged_root = Path(staged) / "gstack"
            # Avoid symlink creation failures on unprivileged Windows accounts.
            copy_symlinks = os.name != "nt"
            shutil.copytree(checkout, staged_root, ignore=shutil.ignore_patterns(".git"), symlinks=copy_symlinks)
            (staged_root / ".bflow-gstack-revision").write_text(
                f"{REVISION}\nhosts={','.join(sorted(mapped_hosts))}\n",
                encoding="utf-8",
            )
            if target.exists() or target.is_symlink():
                raise ValueError(f"An existing gstack installation was preserved: {target}")
            staged_root.rename(target)
    return target


def ensure_browser(home: Path) -> None:
    target = home / ".claude" / "skills" / "gstack" / "bin" / "gstack-browser-ensure"
    for item in (target, *target.parents):
        if item.is_symlink():
            raise ValueError(f"gstack path contains a symlink: {item}")
        if item == home:
            break
    if not target.is_file():
        raise ValueError("gstack runtime is missing; run python3 install.py --gstack-only first")
    bash_bin = _find_bash()
    if not bash_bin:
        raise ValueError("gstack browser setup requires Bash")
    env = {k: os.environ[k] for k in WINDOWS_ENV_KEYS if k in os.environ}
    bun_bin = _find_bun()
    _prepend_tool_dirs(env, bash_bin, *([bun_bin] if bun_bin else []))
    env.update(HOME=str(home), USERPROFILE=str(home), XDG_CONFIG_HOME=str(home / ".config"),
               XDG_DATA_HOME=str(home / ".local/share"), XDG_CACHE_HOME=str(home / ".cache"),
               XDG_STATE_HOME=str(home / ".local/state"))
    subprocess.run([bash_bin, str(target)], env=env, check=True, timeout=900)


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path.home())
    parser.add_argument("--host", choices=("codex", "opencode", "antigravity"), default="codex")
    args = parser.parse_args()
    try:
        path = install(args.home.expanduser().resolve(), [args.host])
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"gstack installation failed: {error}", file=sys.stderr)
        sys.exit(1)
    print(f"gstack runtime installed at {path}")
    print(f"For browser QA, run {path / 'bin/gstack-browser-ensure'}")
