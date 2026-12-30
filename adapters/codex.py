#!/usr/bin/env python3
"""Translate Codex prompt events into the shared B-flow protocol."""
import importlib.util
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys


def load_hook(name):
    hooks = Path(__file__).resolve().parent.parent / "hooks"
    spec = importlib.util.spec_from_file_location(name, hooks / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            raise ValueError("Empty hook payload")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("Hook payload must be a JSON object")
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"B-flow codex adapter error: {exc}", file=sys.stderr)
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "ask",
                "permissionDecisionReason": f"B-flow guard error (failing closed): {exc}",
            }
        }))
        return

    event = payload.get("hook_event_name")
    workspace = payload.get("cwd") or payload.get("workspace") or os.getcwd()
    if event == "PreToolUse":
        tool_input = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
        raw_cmd = tool_input.get("command")
        if raw_cmd is None:
            raw_cmd = tool_input.get("cmd", "")
        if isinstance(raw_cmd, list):
            parts = [str(part) for part in raw_cmd]
            command = subprocess.list2cmdline(parts) if os.name == "nt" else shlex.join(parts)
        else:
            command = str(raw_cmd or "")
        guard = load_hook("git_commit_guard")
        reason = ""
        decision = "ask"
        if guard.inspect_command(command):
            scan_dir = guard.extract_git_dir(command, workspace)
            outcome, details = guard.scan_staged_for_secrets(scan_dir)
            if outcome == "leak":
                decision = "deny"
                reason = f"SECRET LEAK DETECTED BY BETTERLEAKS: Commit blocked.\n{details}"
            else:
                reason = f"Git commit requires user confirmation. Secret scan ({outcome}): {details}"
        elif any((Path(workspace) / name).exists() for name in ("graphify-out", ".code-review-graph")):
            search_guard = load_hook("code_search_guard")
            result = search_guard.check_run_command({"CommandLine": command})
            if result.get("decision") == "deny":
                reason = result.get("reason", "Code search blocked")
                decision = "deny"
        if reason:
            print(json.dumps({
                "hookSpecificOutput": {
                    "hookEventName": event,
                    "permissionDecision": decision,
                    "permissionDecisionReason": reason,
                }
            }))
        else:
            print("{}")
        return

    if event != "UserPromptSubmit":
        print("{}")
        return

    env = os.environ.copy()
    env["BFLOW_SESSION_ID"] = str(payload.get("session_id") or "")
    env["BFLOW_TURN_ID"] = str(payload.get("turn_id") or "")
    runtime = Path(__file__).resolve().parent.parent / "runtime" / "bflow_hook.py"
    try:
        proc = subprocess.run(
            [sys.executable, str(runtime)],
            input=json.dumps({"prompt": payload.get("prompt", ""), "workspace": workspace}),
            text=True,
            capture_output=True,
            check=False,
            env=env,
            timeout=15,
        )
        if proc.returncode != 0:
            print(f"B-flow hook exited {proc.returncode}: {proc.stderr}", file=sys.stderr)
            print("{}")
            return
        result = json.loads(proc.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(f"B-flow codex adapter runtime error: {exc}", file=sys.stderr)
        print("{}")
        return

    messages = [item.get("ephemeralMessage", "") for item in result.get("injectSteps", [])]
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": "\n\n".join(messages),
        }
    }))


if __name__ == "__main__":
    main()
