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


def _extract_workspace(payload):
    paths = payload.get("workspacePaths")
    if isinstance(paths, list) and paths and isinstance(paths[0], str):
        return paths[0]
    if isinstance(paths, str) and paths:
        return paths
    return payload.get("workspace") or os.getcwd()


def main():
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            raise ValueError("Empty hook payload")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("Hook payload must be a JSON object")
    except (ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"decision": "force_ask", "reason": f"B-flow guard error: {exc}"}))
        return

    tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    name = tool_call.get("name", "")
    args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}
    workspace = _extract_workspace(payload)

    guard = load("git_commit_guard")
    candidates = guard._command_candidates(payload)
    matched_cmd = next((item for item in candidates if guard.inspect_command(item)), None)
    if matched_cmd is not None:
        scan_dir = guard.extract_git_dir(matched_cmd, workspace)
        outcome, details = guard.scan_staged_for_secrets(scan_dir)
        if outcome == "leak":
            print(json.dumps({
                "decision": "deny",
                "reason": f"SECRET LEAK DETECTED BY BETTERLEAKS: Commit blocked.\n{details}",
            }))
            return
        print(json.dumps({
            "decision": "force_ask",
            "reason": f"Git commit requires user confirmation. Secret scan ({outcome}): {details}",
        }))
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
        for item in candidates:
            result = search.check_run_command({"CommandLine": item})
            if result.get("decision") == "deny":
                print(json.dumps(result))
                return
    print(json.dumps({"decision": "allow"}))


if __name__ == "__main__":
    main()
