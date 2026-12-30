#!/usr/bin/env python3
"""
PreToolUse Hook: Git Commit Permission Guard
Prevents AI agents from committing implicitly.
Always prompts the user for explicit confirmation before any git commit is executed.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys

HOOK_DIR = os.path.dirname(os.path.abspath(__file__))
# .agents/hooks -> .agents -> repo root
REPO_ROOT = os.path.dirname(os.path.dirname(HOOK_DIR))

SEPARATORS = {";", "&&", "||", "|", "&", "(", ")", "\n"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
POWERSHELLS = {"powershell", "powershell.exe", "pwsh", "pwsh.exe"}
CMD_SHELLS = {"cmd", "cmd.exe"}
PYTHON_BINS = {"python", "python3", "python.exe", "python3.exe", "py", "py.exe"}
NODE_BINS = {"node", "node.exe"}
BUN_BINS = {"bun", "bun.exe"}
PERL_BINS = {"perl", "perl.exe"}
RUBY_BINS = {"ruby", "ruby.exe"}
DENO_BINS = {"deno", "deno.exe"}
WRAPPERS = {"env", "command", "exec", "sudo", "nohup", "time", "builtin", "xargs"}
GIT_VALUE_OPTIONS = {
    "-C", "-c", "--git-dir", "--work-tree", "--namespace",
    "--exec-path", "--config-env", "--super-prefix",
}
ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
ALIAS_COMMIT = re.compile(r"^alias\.([A-Za-z0-9_-]+)=[\"']?(?:!.*)?\bcommit(?!-graph)\b", re.IGNORECASE)
PYTHON_COMMIT = re.compile(
    r"\b(?:subprocess|os\.system|os\.popen|Popen|run|call|check_output|check_call)\b[\s\S]*"
    r"\bgit(?:\.exe)?\b[\s\S]*\bcommit(?!-graph)\b",
    re.IGNORECASE,
)
NODE_COMMIT = re.compile(
    r"\b(?:child_process|execSync|execFileSync|spawnSync|exec|spawn)\b[\s\S]*"
    r"\bgit(?:\.exe)?\b[\s\S]*\bcommit(?!-graph)\b",
    re.IGNORECASE,
)
BUN_COMMIT = re.compile(
    r"\b(?:Bun\.spawn(?:Sync)?|Bun\.\$|child_process|execSync|execFileSync|spawnSync|exec|spawn)\b[\s\S]*"
    r"\bgit(?:\.exe)?\b[\s\S]*\bcommit(?!-graph)\b",
    re.IGNORECASE,
)
SCRIPT_COMMIT = re.compile(
    r"\b(?:system|exec|qx|IO\.popen|Open3)\b[\s\S]*\bgit(?:\.exe)?\b[\s\S]*\bcommit(?!-graph)\b",
    re.IGNORECASE,
)
DENO_COMMIT = re.compile(
    r"\b(?:Deno\.Command|Command)\b[\s\S]*\bgit(?:\.exe)?\b[\s\S]*\bcommit(?!-graph)\b",
    re.IGNORECASE,
)
UNPARSABLE_COMMIT = re.compile(r"\bgit(?:\.exe)?\b[\s\S]*\bcommit(?!-graph)\b", re.IGNORECASE)
EMBEDDED_SUBSTITUTION = re.compile(r"\$\((.*?)\)|`([^`]+)`", re.DOTALL)


def _strip_quotes(token):
    if len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"'):
        return token[1:-1]
    return token


def _token_has_substitution_commit(token):
    # Single-quoted strings do not expand $(...) or backticks in POSIX/PowerShell.
    if len(token) >= 2 and token[0] == "'" and token[-1] == "'":
        return False
    for match in EMBEDDED_SUBSTITUTION.finditer(token):
        subcmd = match.group(1) if match.group(1) is not None else match.group(2)
        if _command_has_commit(subcmd):
            return True
    return False


def _is_commit_subcommand(token):
    token = token.lower()
    return token == "commit" or (token.startswith("commit-") and token != "commit-graph")


def _split(command):
    # posix=False keeps Windows backslashes intact (e.g. C:\Program Files\Git\cmd\git.exe).
    lexer = shlex.shlex(command, posix=False, punctuation_chars="();<>|&`")
    lexer.whitespace_split = True
    # Shell comments start only at a word boundary; '#' inside a word is literal.
    lexer.commenters = ""
    return list(lexer)


def _command_has_commit(command):
    # A backslash-newline is a line continuation, not a token boundary.
    command = re.sub(r"\\\r?\n", " ", command)
    try:
        tokens = _split(command)
    except ValueError:
        # Unparsable quoting: fail closed when commit intent is visible.
        return bool(UNPARSABLE_COMMIT.search(command))
    return _tokens_have_commit(tokens)


def _join_unclosed_config(tokens, start_idx):
    """Join tokens like ['alias.x="!git', 'commit"'] split inside an inner quote."""
    parts = [_strip_quotes(tokens[start_idx])]
    idx = start_idx + 1
    first = parts[0]
    quote = '"' if first.count('"') % 2 == 1 else ("'" if first.count("'") % 2 == 1 else None)
    if quote:
        while idx < len(tokens) and tokens[idx] not in SEPARATORS:
            nxt = tokens[idx]
            parts.append(nxt)
            idx += 1
            if quote in nxt:
                break
    return " ".join(parts), idx


def _extract_command_tail(tokens, start_idx):
    parts = []
    j = start_idx
    while j < len(tokens) and tokens[j] not in SEPARATORS:
        parts.append(_strip_quotes(tokens[j]))
        j += 1
    return " ".join(parts)


def _tokens_have_commit(tokens):
    exe_suffixes = (".exe", ".cmd", ".bat", ".com", ".ps1")
    at_cmd_start = True
    segment_start = 0
    piped_from = []
    i = 0
    while i < len(tokens):
        raw_tok = tokens[i]
        # PowerShell call operator: &(Get-Command git) commit -m x or & (Get-Command git) commit -m x
        if at_cmd_start and raw_tok in {"&", "&("} and i + 1 < len(tokens):
            start = i + 1 if raw_tok == "&(" else i + 2
            if raw_tok == "&" and tokens[i + 1] != "(":
                start = i + 1
            close = next((k for k in range(start, len(tokens)) if tokens[k] == ")"), -1)
            if close > start:
                inner = " ".join(_strip_quotes(t) for t in tokens[start:close])
                if re.search(r"^\s*(?:get-command|gcm)\s+git(?:\.exe)?\b", inner, re.IGNORECASE):
                    after_paren = _extract_command_tail(tokens, close + 1)
                    if _command_has_commit(f"git {after_paren}"):
                        return True
        if raw_tok in SEPARATORS:
            if raw_tok == "|":
                piped_from = tokens[segment_start:i]
            elif raw_tok != "&" or not at_cmd_start:
                piped_from = []
            segment_start = i + 1
            at_cmd_start = True
            i += 1
            continue

        if _token_has_substitution_commit(raw_tok):
            return True

        tok = _strip_quotes(raw_tok)
        if not at_cmd_start:
            i += 1
            continue

        # Join unquoted Windows paths split on spaces (e.g. C:\Program Files\Git\cmd\git.exe).
        if re.match(r"^[A-Za-z]:\\", tok) and not tok.lower().endswith(exe_suffixes):
            parts = [tok]
            j = i + 1
            while j < len(tokens) and tokens[j] not in SEPARATORS:
                nxt = _strip_quotes(tokens[j])
                if "\\" in nxt or nxt.lower().endswith(exe_suffixes):
                    parts.append(nxt)
                    j += 1
                    if nxt.lower().endswith(exe_suffixes):
                        break
                else:
                    break
            tok = " ".join(parts)
            i = j - 1

        if ENV_ASSIGN.match(tok):
            i += 1
            continue

        base = os.path.basename(tok.replace("\\", "/")).lower()

        if base == "env":
            j = i + 1
            while j < len(tokens) and tokens[j] not in SEPARATORS:
                option = _strip_quotes(tokens[j])
                if option in {"-S", "--split-string"} and j + 1 < len(tokens):
                    if _command_has_commit(_strip_quotes(tokens[j + 1])):
                        return True
                    j += 2
                    continue
                if option.startswith("--split-string="):
                    if _command_has_commit(option.split("=", 1)[1]):
                        return True
                elif option.startswith("-S") and len(option) > 2:
                    if _command_has_commit(option[2:]):
                        return True
                elif option.startswith("-") or ENV_ASSIGN.match(option):
                    j += 1
                    continue
                else:
                    break
                j += 1
            i = j
            continue

        if base in {"iex", "invoke-expression"}:
            if i + 1 < len(tokens) and _command_has_commit(_extract_command_tail(tokens, i + 1)):
                return True
            if piped_from:
                src = piped_from
                if _strip_quotes(src[0]).lower() in {"echo", "printf", "write-output"}:
                    src = src[1:]
                piped_cmd = " ".join(_strip_quotes(t) for t in src)
                if piped_cmd and _command_has_commit(piped_cmd):
                    return True
            at_cmd_start = False
            i += 1
            continue

        if base in {"start-process", "saps", "start"}:
            tail = _extract_command_tail(tokens, i + 1)
            if re.search(r"\bgit(?:\.exe)?\b", tail, re.IGNORECASE) and re.search(r"\bcommit(?!-graph)\b", tail, re.IGNORECASE):
                return True
            at_cmd_start = False
            i += 1
            continue

        if base == "find":
            j = i + 1
            while j < len(tokens) and tokens[j] not in SEPARATORS:
                option = _strip_quotes(tokens[j]).lower()
                if option in {"-exec", "-execdir"} and j + 1 < len(tokens):
                    if _tokens_have_commit(tokens[j + 1:]):
                        return True
                    break
                j += 1
            at_cmd_start = False
            i = j + 1
            continue

        if base == "xargs":
            j = i + 1
            while j < len(tokens) and tokens[j] not in SEPARATORS:
                option = _strip_quotes(tokens[j])
                if option in {"-I", "-n", "-P", "-d", "-E", "-s", "-L", "-a", "--arg-file"} and j + 1 < len(tokens):
                    j += 2
                    continue
                if option.startswith("-"):
                    j += 1
                    continue
                break
            i = j
            continue

        if base in WRAPPERS:
            i += 1
            continue

        if base in POWERSHELLS:
            j = i + 1
            while j < len(tokens) and tokens[j] not in SEPARATORS:
                option = _strip_quotes(tokens[j]).lower()
                if option in {"-c", "-command"} and j + 1 < len(tokens):
                    if _command_has_commit(_extract_command_tail(tokens, j + 1)):
                        return True
                    break
                j += 1
            at_cmd_start = False
            i += 1
            continue

        if base in CMD_SHELLS:
            j = i + 1
            while j < len(tokens) and tokens[j] not in SEPARATORS:
                option = _strip_quotes(tokens[j]).lower()
                if option in {"/c", "/k"} and j + 1 < len(tokens):
                    if _command_has_commit(_extract_command_tail(tokens, j + 1)):
                        return True
                    break
                j += 1
            at_cmd_start = False
            i += 1
            continue

        if base in SHELLS or base == "eval":
            j = i + 1
            while j < len(tokens) and tokens[j] not in SEPARATORS:
                option = _strip_quotes(tokens[j])
                is_shell_c = base != "eval" and option.startswith("-") and not option.startswith("--") and "c" in option[1:]
                if is_shell_c and j + 1 < len(tokens):
                    if _command_has_commit(_strip_quotes(tokens[j + 1])):
                        return True
                    break
                j += 1
            if base == "eval" and i + 1 < len(tokens):
                if _command_has_commit(_extract_command_tail(tokens, i + 1)):
                    return True
            at_cmd_start = False
            i += 1
            continue

        if base in PYTHON_BINS:
            j = i + 1
            while j < len(tokens) and tokens[j] not in SEPARATORS:
                option = _strip_quotes(tokens[j])
                if option == "-c" and j + 1 < len(tokens):
                    code = _strip_quotes(tokens[j + 1])
                    if PYTHON_COMMIT.search(code):
                        return True
                    break
                j += 1
            at_cmd_start = False
            i += 1
            continue

        if base in NODE_BINS:
            j = i + 1
            while j < len(tokens) and tokens[j] not in SEPARATORS:
                option = _strip_quotes(tokens[j])
                if option in {"-e", "--eval"} and j + 1 < len(tokens):
                    code = _strip_quotes(tokens[j + 1])
                    if NODE_COMMIT.search(code):
                        return True
                    break
                j += 1
            at_cmd_start = False
            i += 1
            continue

        if base in BUN_BINS:
            j = i + 1
            while j < len(tokens) and tokens[j] not in SEPARATORS:
                option = _strip_quotes(tokens[j])
                if option in {"-e", "--eval"} and j + 1 < len(tokens):
                    if BUN_COMMIT.search(_strip_quotes(tokens[j + 1])):
                        return True
                    break
                j += 1
            at_cmd_start = False
            i += 1
            continue

        if base in PERL_BINS or base in RUBY_BINS:
            j = i + 1
            while j < len(tokens) and tokens[j] not in SEPARATORS:
                option = _strip_quotes(tokens[j])
                if option == "-e" and j + 1 < len(tokens):
                    if SCRIPT_COMMIT.search(_strip_quotes(tokens[j + 1])):
                        return True
                    break
                j += 1
            at_cmd_start = False
            i += 1
            continue

        if base in DENO_BINS:
            j = i + 1
            while j < len(tokens) and tokens[j] not in SEPARATORS:
                option = _strip_quotes(tokens[j])
                if option in {"eval", "-e"} and j + 1 < len(tokens):
                    if DENO_COMMIT.search(_strip_quotes(tokens[j + 1])):
                        return True
                    break
                j += 1
            at_cmd_start = False
            i += 1
            continue

        if base in {"git", "git.exe"}:
            aliases = set()
            j = i + 1
            while j < len(tokens) and tokens[j] not in SEPARATORS:
                argument = _strip_quotes(tokens[j])
                if argument.startswith("-"):
                    if argument in {"-c", "--config-env"} and j + 1 < len(tokens):
                        cfg, next_j = _join_unclosed_config(tokens, j + 1)
                        match = ALIAS_COMMIT.match(cfg)
                        if match:
                            aliases.add(match.group(1).lower())
                        j = next_j
                        continue
                    if argument.startswith("-c") and len(argument) > 2:
                        cfg, next_j = _join_unclosed_config([argument[2:], *tokens[j + 1:]], 0)
                        match = ALIAS_COMMIT.match(cfg)
                        if match:
                            aliases.add(match.group(1).lower())
                        j += next_j
                        continue
                    if argument in GIT_VALUE_OPTIONS:
                        j += 2
                    else:
                        j += 1
                    continue
                if _is_commit_subcommand(argument) or argument.lower() in aliases:
                    return True
                break
            at_cmd_start = False
            i = max(j, i + 1)
            continue

        at_cmd_start = False
        i += 1
    return False


def inspect_command(command_str):
    if not command_str or not isinstance(command_str, str):
        return False
    return _command_has_commit(command_str)


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _shapes_valid(payload):
    if not isinstance(payload, dict):
        return False
    for key in ("toolCall", "tool_input"):
        value = payload.get(key)
        if value is not None and not isinstance(value, dict):
            return False
    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict):
        args = tool_call.get("args")
        if args is not None and not isinstance(args, dict):
            return False
    return True


def _tool_name(payload):
    tool_call = _as_dict(payload.get("toolCall"))
    return str(
        payload.get("toolName")
        or payload.get("tool_name")
        or tool_call.get("name")
        or tool_call.get("toolName")
        or ""
    )


def _command_candidates(payload):
    tool_call = _as_dict(payload.get("toolCall"))
    args = _as_dict(tool_call.get("args"))
    tool_input = _as_dict(payload.get("tool_input"))

    candidates = [
        tool_input.get("command"),
        args.get("CommandLine"),
        args.get("command"),
    ]

    # Antigravity persistent shells: manage_task(action=send_input, Input="<shell text>").
    action = str(args.get("Action") or args.get("action") or "").lower()
    if action == "send_input":
        candidates.extend([args.get("Input"), args.get("input")])

    if "send_command_input" in _tool_name(payload).lower():
        candidates.extend(value for value in args.values() if isinstance(value, str))

    return [c for c in candidates if isinstance(c, str) and c]


def _resolve_dir(target, base_dir):
    candidate = target if os.path.isabs(target) else os.path.join(base_dir, target)
    return os.path.normpath(candidate) if os.path.isdir(candidate) else candidate


def extract_git_dir(command_str, default_cwd=None):
    """Return target repo path for the git commit invocation (`cd`, `-C`, `--work-tree`, `--git-dir`)."""
    fallback = default_cwd or os.getcwd()
    if not command_str or not isinstance(command_str, str):
        return fallback
    try:
        tokens = _split(command_str)
    except ValueError:
        return fallback

    # Split into sequential command segments so unrelated git commands do not override commit cwd.
    segments = []
    cur = []
    for tok in tokens:
        if tok in SEPARATORS:
            if cur:
                segments.append(cur)
                cur = []
        else:
            cur.append(tok)
    if cur:
        segments.append(cur)

    current_dir = fallback
    last_git_dir = None
    for seg in segments:
        first = os.path.basename(_strip_quotes(seg[0]).replace("\\", "/")).lower()
        if first in {"cd", "set-location", "pushd"} and len(seg) >= 2:
            dest = _strip_quotes(seg[1])
            if dest and dest != "-":
                current_dir = _resolve_dir(dest, current_dir)
            continue
        if first not in {"git", "git.exe"}:
            continue

        inv_dir = current_dir
        aliases = set()
        is_commit = False
        j = 1
        while j < len(seg):
            arg = _strip_quotes(seg[j])
            target = None
            if arg == "-C" and j + 1 < len(seg):
                target = _strip_quotes(seg[j + 1])
                j += 2
            elif arg.startswith("-C") and len(arg) > 2:
                target = arg[2:]
                j += 1
            elif arg == "--work-tree" and j + 1 < len(seg):
                target = _strip_quotes(seg[j + 1])
                j += 2
            elif arg.startswith("--work-tree="):
                target = arg.split("=", 1)[1]
                j += 1
            elif arg == "--git-dir" and j + 1 < len(seg):
                git_dir = _strip_quotes(seg[j + 1])
                resolved = _resolve_dir(git_dir, inv_dir)
                inv_dir = os.path.dirname(resolved) if os.path.basename(resolved) == ".git" else resolved
                j += 2
            elif arg.startswith("--git-dir="):
                git_dir = arg.split("=", 1)[1]
                resolved = _resolve_dir(git_dir, inv_dir)
                inv_dir = os.path.dirname(resolved) if os.path.basename(resolved) == ".git" else resolved
                j += 1
            elif arg in {"-c", "--config-env"} and j + 1 < len(seg):
                cfg, next_j = _join_unclosed_config(seg, j + 1)
                match = ALIAS_COMMIT.match(cfg)
                if match:
                    aliases.add(match.group(1).lower())
                j = next_j
            elif arg.startswith("-c") and len(arg) > 2:
                cfg, next_j = _join_unclosed_config([arg[2:], *seg[j + 1:]], 0)
                match = ALIAS_COMMIT.match(cfg)
                if match:
                    aliases.add(match.group(1).lower())
                j += next_j
            elif arg.startswith("-"):
                j += 2 if arg in GIT_VALUE_OPTIONS else 1
            else:
                is_commit = _is_commit_subcommand(arg) or arg.lower() in aliases
                break
            if target:
                inv_dir = _resolve_dir(target, inv_dir)

        last_git_dir = inv_dir
        if is_commit:
            return inv_dir

    return last_git_dir if (last_git_dir and len(segments) == 1) else current_dir


def scan_staged_for_secrets(cwd=None):
    """
    Scans git staged changes for sensitive credentials and secrets using betterleaks.
    Returns a tuple (outcome: str, report: str) where outcome is one of:
      - "leak": secrets were detected
      - "passed": scanner ran cleanly and found no secrets
      - "skipped": betterleaks binary is not installed or not in PATH
      - "error": scanner execution failed or timed out
    """
    if os.environ.get("BETTERLEAKS_TEST_MODE") == "1":
        override_findings = os.environ.get("BETTERLEAKS_MOCK_FINDINGS")
        if override_findings is not None:
            if override_findings.strip():
                return "leak", override_findings
            return "passed", "no leaks found"

        override_outcome = os.environ.get("BETTERLEAKS_MOCK_OUTCOME")
        if override_outcome in {"skipped", "error", "passed", "leak"}:
            default_details = "no leaks found" if override_outcome == "passed" else f"betterleaks {override_outcome}"
            return override_outcome, os.environ.get("BETTERLEAKS_MOCK_DETAILS", default_details)

    betterleaks_bin = shutil.which("betterleaks") or shutil.which("betterleaks.exe")
    if not betterleaks_bin:
        for name in ("betterleaks", "betterleaks.exe"):
            candidate = os.path.expanduser(f"~/.local/bin/{name}")
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                betterleaks_bin = candidate
                break

    if not betterleaks_bin:
        return "skipped", "betterleaks not installed or not in PATH"

    target_dir = cwd or os.getcwd()
    try:
        proc = subprocess.run(
            [betterleaks_bin, "git", "--staged", "--no-banner", "--no-color", "--verbose", "--legacy-print", "--redact=100"],
            cwd=target_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if proc.returncode != 0:
            details = (proc.stdout or proc.stderr or "").strip()
            stderr_text = proc.stderr or ""
            is_fatal = " FTL " in stderr_text or "not a git repository" in stderr_text.lower()
            if proc.returncode == 1 and not is_fatal:
                return "leak", details or "secrets detected"
            return "error", details or f"scanner failed with exit code {proc.returncode}"
        return "passed", "no leaks found"
    except Exception as exc:
        return "error", f"betterleaks scan error: {exc}"


def _workspace_from_payload(payload):
    if isinstance(payload, dict):
        paths = payload.get("workspacePaths") or payload.get("workspace_paths") or []
        if isinstance(paths, list) and paths and isinstance(paths[0], str):
            return paths[0]
        if isinstance(paths, str) and paths:
            return paths
        for key in ("workspace", "cwd"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value
    return os.getcwd()


def main():
    try:
        raw_input = sys.stdin.read()
        if not raw_input.strip():
            print(json.dumps({
                "decision": "force_ask",
                "reason": "⚠️ GIT GUARD ERROR: Empty hook payload; failing closed to prevent unauthorized commits."
            }))
            return
        payload = json.loads(raw_input)
    except Exception:
        print(json.dumps({
            "decision": "force_ask",
            "reason": "⚠️ GIT GUARD ERROR: Hook failed to parse payload; failing closed to prevent unauthorized commits."
        }))
        return

    is_claude = isinstance(payload, dict) and "tool_input" in payload

    try:
        if _shapes_valid(payload):
            blocked = any(inspect_command(command) for command in _command_candidates(payload))
        else:
            blocked = True
    except Exception:
        # A guard that cannot inspect must ask, never silently allow.
        blocked = True

    if blocked:
        # Pre-flight security scan: Check staged files for secrets with betterleaks
        ws = _workspace_from_payload(payload)
        matched_cmd = next((c for c in _command_candidates(payload) if inspect_command(c)), "")
        scan_dir = extract_git_dir(matched_cmd, ws)
        outcome, leak_details = scan_staged_for_secrets(scan_dir)
        if outcome == "leak":
            leak_reason = (
                "🚨 SECRET LEAK DETECTED BY BETTERLEAKS: Staged changes contain sensitive credentials or secrets.\n"
                "Commit aborted to protect against credential leakage.\n\n"
                f"Findings:\n{leak_details}\n\n"
                "Action Required: Unstage or remove secrets (e.g. via 'git restore --staged <file>') before committing."
            )
            if is_claude:
                sys.stderr.write(f"{leak_reason}\n")
                sys.exit(2)

            print(json.dumps({
                "decision": "deny",
                "reason": leak_reason
            }))
            return

        if outcome == "passed":
            scan_status = "Secrets scan passed: No secrets detected in staged changes by betterleaks."
        elif outcome == "skipped":
            scan_status = f"Secrets scan SKIPPED: {leak_details}."
        else:
            scan_status = f"Secrets scan FAILED: {leak_details}."

        reason = (
            "⚠️ GIT COMMIT CONFIRMATION REQUIRED: "
            "AI agent is attempting to execute a git commit. "
            "Implicit commits are blocked. "
            f"{scan_status} "
            "Please verify the staged changes and confirm if you want to proceed."
        )

        # If invoked in Claude Code hook runner
        if is_claude:
            sys.stderr.write(f"{reason}\n")
            sys.exit(2)

        # Antigravity hook runner: force_ask prompts the user directly in the UI
        print(json.dumps({
            "decision": "force_ask",
            "reason": reason
        }))
        return

    print(json.dumps({"decision": "allow"}))


if __name__ == "__main__":
    main()
