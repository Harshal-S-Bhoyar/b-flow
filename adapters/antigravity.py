#!/usr/bin/env python3
"""Adapt portable guard scripts to Antigravity tool events."""
import importlib.util
import json
import os
from pathlib import Path
import sys


def load(name):
    path = Path(__file__).resolve().parent.parent / "hooks" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    payload = json.load(sys.stdin)
    tool_call = payload.get("toolCall", {})
    name = tool_call.get("name", "")
    args = tool_call.get("args", {})
    workspace = payload.get("workspace") or os.getcwd()
    if payload.get("workspacePaths"):
        workspace = payload["workspacePaths"][0]
    guard = load("git_commit_guard")
    if any(guard.inspect_command(item) for item in guard._command_candidates(payload)):
        print(json.dumps({"decision": "force_ask", "reason": "Git commit requires user confirmation."}))
        return
    graph_ready = any((Path(workspace) / marker).exists() for marker in ("graphify-out", ".code-review-graph"))
    if graph_ready:
        search = load("code_search_guard")
        if name == "grep_search":
            print(json.dumps(search.check_grep_search(args)))
            return
        if name == "run_command":
            print(json.dumps(search.check_run_command(args)))
            return
    print(json.dumps({"decision": "allow"}))


if __name__ == "__main__":
    main()
