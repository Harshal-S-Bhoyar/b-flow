#!/usr/bin/env python3
"""
PreToolUse Hook: Codebase Search Guard
Enforces that agents use code-review-graph MCP tools or graphify
whenever searching or exploring the codebase.
"""

import os
import sys
import json
import re
import shlex

CODE_EXTENSIONS = ('.cs', '.ts', '.tsx', '.js', '.jsx', '.py', '.go', '.rs', '.java', '.cpp', '.h', '.sql')
DOC_DIRS = {'docs', 'project_documents', 'frontend designe'}
SEARCH_TOOLS = {'grep', 'rg', 'ripgrep', 'ag'}

def is_doc_target(target):
    if not target:
        return False
    norm = os.path.normpath(target).replace('\\', '/').lower()
    parts = [p for p in norm.split('/') if p and p != '.']
    if any(p in ('src', 'tests') for p in parts):
        return False
    if any(norm.endswith(ext) for ext in CODE_EXTENSIONS):
        return False
    return any(d in parts for d in DOC_DIRS)

def is_doc_search(search_path, includes):
    # Documentation SearchPath cannot override code includes
    if includes and isinstance(includes, list):
        if any(any(inc.lower().endswith(ext) for ext in CODE_EXTENSIONS) for inc in includes):
            return False

    search_path_lower = (search_path or '').strip().lower()
    if not search_path_lower:
        if includes and isinstance(includes, list):
            doc_exts = ('.md', '.txt', '.json', '.yml', '.yaml', '.csv')
            return bool(includes) and all(any(inc.lower().endswith(ext) for ext in doc_exts) for inc in includes)
        return False

    # All targets must be documentation; deny mixed targets
    targets = [p.strip() for p in search_path_lower.split() if p.strip()]
    if not targets:
        targets = [search_path_lower]

    return all(is_doc_target(target) for target in targets)

def check_grep_search(args):
    search_path = args.get('SearchPath', '')
    includes = args.get('Includes', [])

    if is_doc_search(search_path, includes):
        return {"decision": "allow"}

    return {
        "decision": "deny",
        "reason": (
            "MANDATORY CODE SEARCH GUARD: Direct grep_search on codebase files is restricted.\n"
            "This repository has active knowledge graphs. You MUST use either:\n"
            "1. code-review-graph MCP tools: 'semantic_search_nodes_tool', 'query_graph_tool', 'get_review_context_tool'\n"
            "2. graphify: 'query_graph' tool or run 'graphify query \"<question>\"'\n\n"
            "Narrow scope using the graph first, then view specific source files."
        )
    }

def is_codebase_scan(cmd_part):
    if is_doc_command(cmd_part):
        return False
    cmd_lower = cmd_part.lower().strip()
    file_readers = (r'\bcat\b', r'\bhead\b', r'\btail\b', r'\bfind\b', r'\bxargs\b', r'\btree\b')
    if any(re.search(pat, cmd_lower) for pat in file_readers):
        return True
    if any(ext in cmd_lower for ext in CODE_EXTENSIONS):
        return True
    if bool(re.search(r'\b(src|tests)($|[/\\\s"\'`])', cmd_lower)):
        return True
    return False

def _split_command(cmd_str):
    try:
        return shlex.split(cmd_str)
    except ValueError:
        return cmd_str.split()


def is_doc_command(cmd_str):
    # Scope comes from path operands only; a search term such as "docs" is not a path.
    scoped = False
    for segment in cmd_str.split('|'):
        tokens = _split_command(segment)
        if not tokens:
            continue
        tool = os.path.basename(tokens[0])
        operands = [t for t in tokens[1:] if not t.startswith('-') and not t.isdigit()]
        # grep's first bare operand is its pattern, not a path.
        targets = operands[1:] if tool in SEARCH_TOOLS else operands
        if not targets:
            continue
        if not all(is_doc_target(target) for target in targets):
            return False
        scoped = True
    return scoped

def check_run_command(args):
    cmd = (args.get('CommandLine', '') or '').strip()
    if not cmd:
        return {"decision": "allow"}

    # Detect searches anywhere in command, including after cd and separators
    subcmds = re.split(r'&&|\|\||;|\n', cmd)
    for subcmd in subcmds:
        subcmd = subcmd.strip()
        if not subcmd:
            continue

        pipe_parts = [p.strip() for p in subcmd.split('|')]
        has_search_tool = any(re.search(r'\b(grep|rg|ripgrep|ag)\b', p) for p in pipe_parts)
        if not has_search_tool:
            continue

        # Pipeline consumer check: only allow if input is confined to documentation
        if len(pipe_parts) > 1 and re.search(r'\b(grep|rg|ripgrep)\b', pipe_parts[-1]):
            if any(is_codebase_scan(p) for p in pipe_parts):
                return {
                    "decision": "deny",
                    "reason": (
                        "MANDATORY CODE SEARCH GUARD: Direct search on codebase files via pipeline is restricted.\n"
                        "This repository has active knowledge graphs. You MUST use either:\n"
                        "1. code-review-graph MCP tools: 'semantic_search_nodes_tool', 'query_graph_tool', 'get_review_context_tool'\n"
                        "2. graphify: 'query_graph' tool or run 'graphify query \"<question>\"'\n\n"
                        "Narrow scope using the graph first, then view specific source files."
                    )
                }
            if is_doc_command(subcmd):
                continue
            return {
                "decision": "deny",
                "reason": (
                    "MANDATORY CODE SEARCH GUARD: Direct search on codebase files via pipeline is restricted.\n"
                    "This repository has active knowledge graphs. You MUST use either:\n"
                    "1. code-review-graph MCP tools: 'semantic_search_nodes_tool', 'query_graph_tool', 'get_review_context_tool'\n"
                    "2. graphify: 'query_graph' tool or run 'graphify query \"<question>\"'\n\n"
                    "Narrow scope using the graph first, then view specific source files."
                )
            }

        if is_doc_command(subcmd):
            continue

        return {
            "decision": "deny",
            "reason": (
                "MANDATORY CODE SEARCH GUARD: Direct grep/ripgrep on codebase files is restricted.\n"
                "This repository has active knowledge graphs. You MUST use either:\n"
                "1. code-review-graph MCP tools: 'semantic_search_nodes_tool', 'query_graph_tool', 'get_review_context_tool'\n"
                "2. graphify: 'query_graph' tool or run 'graphify query \"<question>\"'\n\n"
                "Narrow scope using the graph first, then view specific source files."
            )
        }

    return {"decision": "allow"}

def main():
    try:
        raw_input = sys.stdin.read()
        if not raw_input.strip():
            raise ValueError("Empty hook payload")

        payload = json.loads(raw_input)
        tool_call = payload.get('toolCall', {})
        tool_name = tool_call.get('name', '')
        args = tool_call.get('args', {})

        if tool_name == 'grep_search':
            result = check_grep_search(args)
        elif tool_name == 'run_command':
            result = check_run_command(args)
        else:
            result = {"decision": "allow"}

        print(json.dumps(result))
    except Exception as e:
        # An uninspectable command must not bypass the search guard.
        print(json.dumps({"decision": "deny", "reason": f"Search guard error: {str(e)}"}))

def _self_test():
    cases = [
        ('rg foo docs/', True),
        ('rg docs .', False),
        ('rg docs', False),
        ('grep -rn foo src/ docs/', False),
        ('cat docs/a.md | grep foo', True),
        ('rg --include=*.md foo docs/', True),
        ('grep -rn "order" docs/ CONTEXT.md', False),
    ]
    for command, expected in cases:
        actual = is_doc_command(command)
        if actual != expected:
            raise AssertionError(f'{command!r}: expected {expected}, got {actual}')
    print(f'self-test passed: {len(cases)} cases')


if __name__ == '__main__':
    if '--self-test' in sys.argv:
        _self_test()
    else:
        main()
