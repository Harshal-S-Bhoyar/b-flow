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
DOC_DIRS = {'docs', 'project_documents'}
DOC_FILES = {'readme.md'}
SEARCH_TOOLS = {'grep', 'rg', 'ripgrep', 'ag', 'select-string', 'sls', 'findstr'}
LITERAL_PRINTERS = {'echo', 'printf', 'write-output'}
VALUE_FLAGS = {
    '-g', '--glob', '-e', '--regexp', '-f', '--file', '-t', '--type',
    '-T', '--type-not', '-A', '-B', '-C', '-m', '--max-count',
    '--include', '--exclude', '--exclude-dir', '--max-depth',
    '-path', '-pattern', '-include', '-exclude',
}


def _strip_quotes(token):
    if len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"'):
        return token[1:-1]
    return token


def _normalize_tool(token):
    base = os.path.basename(_strip_quotes(token).replace('\\', '/')).lower()
    if base.endswith('.exe'):
        base = base[:-4]
    return base


def is_doc_target(target):
    if not target:
        return False
    norm = os.path.normpath(_strip_quotes(target)).replace('\\', '/').lower()
    parts = [p for p in norm.split('/') if p and p != '.']
    if any(p in ('src', 'tests') for p in parts):
        return False
    if any(norm.endswith(ext) for ext in CODE_EXTENSIONS):
        return False
    if norm in DOC_FILES or (len(parts) == 1 and parts[0] in DOC_FILES):
        return True
    return any(d in parts for d in DOC_DIRS)


def is_doc_search(search_path, includes):
    # Documentation SearchPath cannot override code includes
    if includes and isinstance(includes, list):
        if any(any(inc.lower().endswith(ext) for ext in CODE_EXTENSIONS) for inc in includes):
            return False

    search_path_raw = (search_path or '').strip()
    if not search_path_raw:
        if includes and isinstance(includes, list):
            doc_exts = ('.md', '.txt')
            return bool(includes) and all(any(inc.lower().endswith(ext) for ext in doc_exts) for inc in includes)
        return False

    # Split only explicit list separators so folder names containing spaces stay intact.
    if ',' in search_path_raw or ';' in search_path_raw:
        targets = [p.strip() for p in re.split(r'[,;]', search_path_raw) if p.strip()]
    else:
        targets = [search_path_raw]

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


def _split_command(cmd_str):
    # posix=False preserves Windows backslash paths such as docs\a.md.
    try:
        return shlex.split(cmd_str, posix=False)
    except ValueError:
        return cmd_str.split()


def _extract_search_targets(tokens):
    tool = _normalize_tool(tokens[0])
    operands = []
    has_pattern_flag = False
    i = 1
    while i < len(tokens):
        raw = tokens[i]
        tok = _strip_quotes(raw)
        low = tok.lower()
        if low in ('-e', '--regexp', '-pattern'):
            has_pattern_flag = True
            i += 2
            continue
        if low == '-path' and i + 1 < len(tokens):
            operands.append(_strip_quotes(tokens[i + 1]))
            i += 2
            continue
        if low in VALUE_FLAGS:
            i += 2
            continue
        if low.startswith('-') or (tool == 'findstr' and low.startswith('/')):
            i += 1
            continue
        if tok.isdigit():
            i += 1
            continue
        operands.append(tok)
        i += 1

    if tool in SEARCH_TOOLS and not has_pattern_flag and operands:
        # First bare operand for search tools is the search pattern, not a path.
        return operands[1:]
    return operands


def is_codebase_scan(cmd_part):
    tokens = _split_command(cmd_part)
    if not tokens:
        return False
    if _normalize_tool(tokens[0]) in LITERAL_PRINTERS:
        return False
    if is_doc_command(cmd_part):
        return False
    cmd_lower = cmd_part.lower().strip()
    file_readers = (r'\bcat\b', r'\bhead\b', r'\btail\b', r'\bfind\b', r'\bxargs\b', r'\btree\b', r'\bget-content\b', r'\bgc\b')
    if any(re.search(pat, cmd_lower) for pat in file_readers):
        return True
    if any(ext in cmd_lower for ext in CODE_EXTENSIONS):
        return True
    if bool(re.search(r'\b(src|tests)($|[/\\\s"\'`])', cmd_lower)):
        return True
    return False


def is_doc_command(cmd_str):
    # Scope comes from path operands only; a search term such as "docs" is not a path.
    scoped = False
    for segment in cmd_str.split('|'):
        tokens = _split_command(segment)
        if not tokens:
            continue
        tool = _normalize_tool(tokens[0])
        if tool in LITERAL_PRINTERS:
            continue
        targets = _extract_search_targets(tokens)
        if not targets:
            continue
        if not all(is_doc_target(target) for target in targets):
            return False
        scoped = True
    return scoped


def _deny_message(text):
    return {
        "decision": "deny",
        "reason": (
            f"{text}\n"
            "This repository has active knowledge graphs. You MUST use either:\n"
            "1. code-review-graph MCP tools: 'semantic_search_nodes_tool', 'query_graph_tool', 'get_review_context_tool'\n"
            "2. graphify: 'query_graph' tool or run 'graphify query \"<question>\"'\n\n"
            "Narrow scope using the graph first, then view specific source files."
        ),
    }


def check_run_command(args):
    cmd = (args.get('CommandLine', '') or '').strip()
    if not cmd:
        return {"decision": "allow"}

    # Detect searches anywhere in command, including after cd and separators.
    # Match actual command tools (tokens[0]), not words inside commit/echo text.
    subcmds = re.split(r'&&|\|\||;|\n', cmd)
    for subcmd in subcmds:
        subcmd = subcmd.strip()
        if not subcmd:
            continue

        pipe_parts = [p.strip() for p in subcmd.split('|') if p.strip()]
        tools = []
        for part in pipe_parts:
            tokens = _split_command(part)
            tools.append(_normalize_tool(tokens[0]) if tokens else '')
        has_search_tool = any(t in SEARCH_TOOLS for t in tools)
        if not has_search_tool:
            continue

        if len(pipe_parts) > 1 and tools[-1] in SEARCH_TOOLS:
            if any(is_codebase_scan(p) for p in pipe_parts[:-1]):
                return _deny_message("MANDATORY CODE SEARCH GUARD: Direct search on codebase files via pipeline is restricted.")
            last_targets = _extract_search_targets(_split_command(pipe_parts[-1]))
            if all(t in LITERAL_PRINTERS for t in tools[:-1]) and not last_targets:
                continue
            if is_doc_command(subcmd):
                continue
            return _deny_message("MANDATORY CODE SEARCH GUARD: Direct search on codebase files via pipeline is restricted.")

        if is_doc_command(subcmd):
            continue

        return _deny_message("MANDATORY CODE SEARCH GUARD: Direct grep/ripgrep/search on codebase files is restricted.")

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
