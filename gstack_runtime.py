"""Install a pinned gstack runtime in a user profile without replacing existing data."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

REVISION = "098b986fa10f26f13cadeae7156e3aebac7c6a06"
URL = "https://github.com/garrytan/gstack.git"


def install(home: Path, hosts: list[str]) -> Path:
    if not hosts:
        raise ValueError("Select at least one host for gstack")
    host = {"codex": "codex", "opencode": "opencode", "antigravity": "agy"}[hosts[0]]
    target = home / ".claude" / "skills" / "gstack"
    for item in (target, *target.parents):
        if item.is_symlink():
            raise ValueError(f"gstack path contains a symlink: {item}")
        if item == home:
            break
    if target.exists():
        marker = target / ".bflow-gstack-revision"
        if not marker.is_symlink() and marker.is_file() and marker.read_text().strip() == REVISION:
            if all((target / path).is_file() for path in ("bin/gstack-skill-start", "bin/gstack-skill-end", "browse/dist/browse")):
                return target
        raise ValueError(f"An existing gstack installation was preserved: {target}")
    if not shutil.which("git") or not shutil.which("bun"):
        raise ValueError("gstack requires Git and Bun >= 1.4.2 on PATH")
    # Isolate the upstream setup's generated host configuration from real user settings.
    with tempfile.TemporaryDirectory(prefix="bflow-gstack-") as directory:
        profile = Path(directory)
        checkout = profile / ".claude" / "skills" / "gstack"
        checkout.parent.mkdir(parents=True)
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR") if k in os.environ}
        env.update(HOME=directory, USERPROFILE=directory, XDG_CONFIG_HOME=str(profile / ".config"),
                   XDG_DATA_HOME=str(profile / ".local/share"), XDG_CACHE_HOME=str(profile / ".cache"),
                   XDG_STATE_HOME=str(profile / ".local/state"), CODEX_HOME=str(profile / ".codex"),
                   LANG="C", LC_ALL="C", CI="1", GSTACK_TELEMETRY="off")
        subprocess.run(["git", "init", str(checkout)], env=env, check=True, timeout=30)
        subprocess.run(["git", "fetch", "--depth", "1", URL, REVISION], cwd=checkout, env=env, check=True, timeout=300)
        subprocess.run(["git", "checkout", "--detach", REVISION], cwd=checkout, env=env, check=True, timeout=60)
        result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=checkout, env=env, check=True, capture_output=True, text=True, timeout=10)
        if result.stdout.strip() != REVISION:
            raise ValueError("Downloaded gstack revision does not match pinned revision")
        subprocess.run(["bash", "setup", "--host", host, "--no-browser"], cwd=checkout, env=env, check=True, timeout=600)
        for required in (checkout / "bin" / "gstack-skill-start", checkout / "bin" / "gstack-skill-end", checkout / "browse" / "dist" / "browse"):
            if not required.is_file():
                raise ValueError(f"gstack setup did not produce {required.name}")
        # Runtime paths are anchored by the user's existing skill instructions.
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".bflow-gstack-", dir=target.parent) as staged:
            staged_root = Path(staged) / "gstack"
            shutil.copytree(checkout, staged_root, ignore=shutil.ignore_patterns(".git"), symlinks=True)
            (staged_root / ".bflow-gstack-revision").write_text(REVISION + "\n")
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
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR") if k in os.environ}
    env.update(HOME=str(home), USERPROFILE=str(home), XDG_CONFIG_HOME=str(home / ".config"),
               XDG_DATA_HOME=str(home / ".local/share"), XDG_CACHE_HOME=str(home / ".cache"),
               XDG_STATE_HOME=str(home / ".local/state"))
    subprocess.run([str(target)], env=env, check=True, timeout=900)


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
