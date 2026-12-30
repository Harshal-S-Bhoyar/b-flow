#!/usr/bin/env python3
"""Gravitas verification runner.

Discovers project-declared validators (see gravitas_verify) instead of
assuming toolchains from language. Historical language->command chains are
kept only as a labeled last-resort fallback when discovery finds nothing.
"""
import importlib.util
import json
import subprocess
import sys
import argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "plugins" / "gravitas-antigravity" / "scripts"))

try:
    from gravitas_verify import discover_validators
    _DISCOVERY = True
except ModuleNotFoundError:
    _DISCOVERY = False

# Last-resort fallback only: used solely when discovery finds no
# project-declared validators. Never preferred over discovered commands.
FALLBACK_CHAINS = {
    "typescript": "npx tsc --noEmit",
    "python": f'"{sys.executable}" -m pytest -q',
    "rust": "cargo test",
    "go": "go test ./...",
    "java": "mvn test",
    "csharp": "dotnet test",
    "ruby": "bundle exec rspec",
    "php": "vendor/bin/phpunit",
}


def detect_language() -> str:
    cwd = Path.cwd()
    checks = [
        ("typescript", "tsconfig.json"),
        ("python", "pyproject.toml"),
        ("python", "setup.py"),
        ("python", "requirements.txt"),
        ("rust", "Cargo.toml"),
        ("go", "go.mod"),
        ("java", "pom.xml"),
        ("java", "build.gradle"),
        ("csharp", "*.sln"),
        ("csharp", "*.csproj"),
        ("ruby", "Gemfile"),
        ("php", "composer.json"),
    ]
    for lang, marker in checks:
        if "*" in marker:
            if any(cwd.glob(marker)):
                return lang
        elif (cwd / marker).exists():
            return lang
    if any(cwd.glob("*.py")) or ((cwd / "tests").is_dir() and any((cwd / "tests").rglob("*.py"))):
        return "python"
    return "unknown"


def _split_chain(command: str) -> list[str]:
    """Split a command string on unquoted && operators."""
    parts = []
    current = []
    quote = None
    i = 0
    while i < len(command):
        ch = command[i]
        if quote:
            current.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            current.append(ch)
            i += 1
            continue
        if command[i:i + 2] == "&&":
            parts.append("".join(current).strip())
            current = []
            i += 2
            continue
        current.append(ch)
        i += 1
    parts.append("".join(current).strip())
    return [p for p in parts if p]


def run_verification(command: str) -> tuple[bool, str]:
    """Run the verification command and return (success, output)."""
    import os
    import shlex
    try:
        commands = _split_chain(command)
        full_output = ""
        use_posix = os.name != "nt"
        for cmd in commands:
            parts = shlex.split(cmd, posix=use_posix)
            if not use_posix:
                parts = [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in ("'", '"') else p for p in parts]
            result = subprocess.run(parts, capture_output=True, text=True, timeout=300)
            full_output += result.stdout + result.stderr
            if result.returncode != 0:
                return False, full_output
        return True, full_output
    except subprocess.TimeoutExpired:
        return False, "ERROR: verification timed out after 300 seconds"
    except Exception as e:
        return False, f"ERROR: {e}"


def main():
    parser = argparse.ArgumentParser(description="Gravitas verification runner")
    parser.add_argument("--lang", help="Override language detection")
    parser.add_argument("--cmd", help="Override verification command")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    language = args.lang or detect_language()

    if args.cmd:
        command = args.cmd
        provenance = "explicit --cmd"
    else:
        catalog = discover_validators(Path.cwd()) if _DISCOVERY else {"validators": []}
        tests = [v for v in catalog["validators"] if v["kind"] == "test"]
        if tests:
            command = " && ".join(" ".join(c) for c in [v["command"] for v in tests])
            provenance = "discovered: " + ", ".join(v["id"] for v in tests)
        elif language == "python" and not importlib.util.find_spec("pytest") and (Path.cwd() / "tests").is_dir():
            command = f'"{sys.executable}" -m unittest discover -s tests -v'
            provenance = "fallback unittest runner (pytest not installed)"
        elif language in FALLBACK_CHAINS:
            command = FALLBACK_CHAINS[language]
            provenance = f"fallback chain for {language} (no project-declared validators found)"
        else:
            print(f"VERDICT: FAIL -- no validators discovered for '{language}'")
            print("Specify --cmd to run verification manually.")
            sys.exit(1)

    print(f"Language: {language}")
    print(f"Command:  {command}")
    print(f"Source:   {provenance}")
    print("Running...")
    print("-" * 60)

    success, output = run_verification(command)

    print(output)
    print("-" * 60)

    if args.json:
        result = {
            "language": language,
            "command": command,
            "success": success,
            "output": output,
            "verdict": "PASS" if success else "FAIL",
        }
        print(json.dumps(result, indent=2))
    else:
        if success:
            print("VERDICT: PASS")
        else:
            print("VERDICT: FAIL -- see output above")

    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
