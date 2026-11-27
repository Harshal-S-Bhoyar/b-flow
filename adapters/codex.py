#!/usr/bin/env python3
"""Translate Codex prompt events into the shared B-flow protocol."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys


def main():
    payload = json.load(sys.stdin)
    event = payload.get("hook_event_name")
    workspace = payload.get("cwd") or payload.get("workspace") or os.getcwd()
    if event == "PreToolUse":
        command = payload.get("tool_input", {}).get("command", "")
        hooks = Path(__file__).resolve().parent.parent / "hooks"
        spec = importlib.util.spec_from_file_location("git_commit_guard", hooks / "git_commit_guard.py")
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        reason = ""
        decision = "ask"
        if guard.inspect_command(command):
            reason = "Git commit requires user confirmation."
        elif any((Path(workspace) / name).exists() for name in ("graphify-out", ".code-review-graph")):
            spec = importlib.util.spec_from_file_location("code_search_guard", hooks / "code_search_guard.py")
            search_guard = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(search_guard)
            result = search_guard.check_run_command({"CommandLine": command})
            if result.get("decision") == "deny":
                reason = result.get("reason", "Code search blocked")
                decision = "deny"
        if reason:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "permissionDecision": decision, "permissionDecisionReason": reason}}))
        else:
            print("{}")
        return
    if event != "UserPromptSubmit":
        print("{}")
        return
    env = os.environ.copy()
    env["BUILD_MATE_BFLOW_SESSION_ID"] = str(payload.get("session_id") or "")
    env["BUILD_MATE_BFLOW_TURN_ID"] = str(payload.get("turn_id") or "")
    runtime = Path(__file__).resolve().parent.parent / "runtime" / "bflow_hook.py"
    proc = subprocess.run([sys.executable, str(runtime)], input=json.dumps({
        "prompt": payload.get("prompt", ""), "workspace": workspace,
    }), text=True, capture_output=True, check=True, env=env)
    result = json.loads(proc.stdout)
    messages = [item.get("ephemeralMessage", "") for item in result.get("injectSteps", [])]
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "\n\n".join(messages)}}))


if __name__ == "__main__":
    main()
