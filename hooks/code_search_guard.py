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
NON_DOC_EXTENSIONS = ('.yaml', '.yml', '.json', '.sh', '.bash', '.ps1', '.bat', '.cmd', '.toml')
DOC_EXTENSIONS = ('.md', '.txt', '.rst', '.adoc')
DOC_TYPES = {'md', 'markdown', 'txt', 'text', 'rst', 'adoc', 'asciidoc'}
DOC_DIRS = {'docs', 'project_documents'}
DOC_FILES = {'readme.md'}
SEARCH_TOOLS = {'grep', 'rg', 'ripgrep', 'ag', 'select-string', 'sls', 'findstr'}
LITERAL_PRINTERS = {'echo', 'printf', 'write-output'}
WRAPPER_TOOLS = {'env', 'command', 'exec', 'nohup', 'time', 'builtin'}
NESTED_SHELLS = {'sh', 'bash', 'zsh', 'dash', 'ksh', 'powershell', 'pwsh', 'cmd'}
GIT_VALUE_OPTIONS = {'-C', '-c', '--git-dir', '--work-tree', '--namespace', '--exec-path', '--config-env', '--super-prefix'}
VALUE_FLAGS = {
    '-g', '--glob', '--glob-case-insensitive', '-e', '--regexp', '-f', '--file', '-t', '--type',
    '-T', '--type-not', '-A', '-B', '-C', '-m', '--max-count',
    '--include', '--exclude', '--exclude-dir', '--max-depth',
    '-path', '-pattern', '-include', '-exclude',
}
INCLUDE_FLAGS = {'-g', '--glob', '--glob-case-insensitive', '--include', '-include'}
CODE_EXT_PATTERN = re.compile(
    r'\.(?:cs|tsx?|jsx?|py[wi]?|go|rs|java|cpp|cc|h|hpp|sql|ya?ml|json|sh|bash|ps1|bat|cmd|toml)(?:\*|\?|,|\}|$)',
    re.I,
)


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
    if any(norm.endswith(ext) for ext in (*CODE_EXTENSIONS, *NON_DOC_EXTENSIONS)):
        return False
    if norm in DOC_FILES or (len(parts) == 1 and parts[0] in DOC_FILES):
        return True
    return any(d in parts for d in DOC_DIRS)


def _expand_simple_braces(pattern):
    # ponytail: one-level brace expansion covers *.{md,py} without pulling in a glob library.
    match = re.search(r'\{([^{}]+)\}', pattern)
    if not match:
        return [pattern]
    prefix = pattern[:match.start()]
    suffix = pattern[match.end():]
    return [f'{prefix}{part.strip()}{suffix}' for part in match.group(1).split(',')]


def _is_unsafe_include(pattern):
    """Return True if a glob/include pattern can match non-doc code files."""
    clean = _strip_quotes(str(pattern or '')).strip().lower()
    if not clean:
        return False
    # Negated globs (e.g. !*.md) invert selection and include code files.
    if clean.startswith('!'):
        return True
    for expanded in _expand_simple_braces(clean):
        if expanded in ('*', '*.*', '**/*'):
            return True
        if CODE_EXT_PATTERN.search(expanded):
            return True
    return False


def is_doc_search(search_path, includes):
    # Documentation SearchPath cannot override code or wildcard includes.
    if includes and isinstance(includes, list):
        if any(_is_unsafe_include(inc) for inc in includes):
            return False

    search_path_raw = (search_path or '').strip()
    if not search_path_raw:
        if includes and isinstance(includes, list):
            return bool(includes) and all(any(inc.lower().endswith(ext) for ext in DOC_EXTENSIONS) for inc in includes)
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
        if tok.startswith('-e') and len(tok) > 2 and not low.startswith('--'):
            has_pattern_flag = True
            i += 1
            continue
        if low == '-path' and i + 1 < len(tokens):
            operands.append(_strip_quotes(tokens[i + 1]))
            i += 2
            continue
        if low in VALUE_FLAGS:
            i += 2
            continue
        if len(tok) > 2 and tok[:2] in ('-g', '-t', '-T') and not low.startswith('--'):
            i += 1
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


def _strip_herestrings(cmd):
    """Remove PowerShell here-string bodies so piped code is not parsed as shell commands."""
    cmd = re.sub(r"@'[ \t]*\r?\n.*?\r?\n'@", " '' ", cmd, flags=re.DOTALL)
    cmd = re.sub(r'@"[ \t]*\r?\n.*?\r?\n"@', ' "" ', cmd, flags=re.DOTALL)
    return cmd


def _split_outside_quotes(text, seps):
    """Split command text on separator strings only when outside single/double quotes."""
    parts = []
    buf = []
    quote = None
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == '\\' and quote == '"' and i + 1 < n:
                nxt = text[i + 1]
                after = text[i + 2] if i + 2 < n else ''
                # Windows paths like "docs\sub\" end with a backslash before the closing quote.
                is_win_trailing = (
                    nxt == '"'
                    and '\\' in ''.join(buf[:-1])
                    and (after == '' or after.isspace() or any(text.startswith(sep, i + 2) for sep in seps))
                )
                if not is_win_trailing:
                    buf.append(nxt)
                    i += 2
                    continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        matched = next((sep for sep in seps if text.startswith(sep, i)), None)
        if matched is not None:
            parts.append(''.join(buf))
            buf = []
            i += len(matched)
            continue
        buf.append(ch)
        i += 1
    parts.append(''.join(buf))
    return parts


def _unwrap_tokens(tokens):
    """Strip env assignments and simple wrappers (env, command, exec, ...) from tokens."""
    i = 0
    while i < len(tokens):
        tok = _strip_quotes(tokens[i])
        if re.match(r'^[A-Za-z_][A-Za-z0-9_]*=', tok):
            i += 1
            continue
        if _normalize_tool(tok) in WRAPPER_TOOLS:
            i += 1
            continue
        break
    return tokens[i:]


def _git_subcommand_index(tokens):
    """Return index of the git subcommand, skipping global options and their values."""
    if not tokens or _normalize_tool(tokens[0]) != 'git':
        return -1
    i = 1
    while i < len(tokens):
        tok = _strip_quotes(tokens[i])
        if tok in GIT_VALUE_OPTIONS:
            i += 2
            continue
        if tok.startswith('-'):
            i += 1
            continue
        return i
    return -1


def _git_work_dir(tokens):
    """Return effective working directory from git -C / --work-tree before the subcommand."""
    sub_idx = _git_subcommand_index(tokens)
    limit = sub_idx if sub_idx >= 0 else len(tokens)
    work_dir = None
    i = 1
    while i < limit:
        tok = _strip_quotes(tokens[i])
        target = None
        if tok == '-C' and i + 1 < limit:
            target = _strip_quotes(tokens[i + 1])
            i += 2
        elif tok.startswith('-C') and len(tok) > 2:
            target = tok[2:]
            i += 1
        elif tok.startswith('--work-tree='):
            target = tok.split('=', 1)[1]
            i += 1
        elif tok == '--work-tree' and i + 1 < limit:
            target = _strip_quotes(tokens[i + 1])
            i += 2
        elif tok in GIT_VALUE_OPTIONS:
            i += 2
        else:
            i += 1
        if target:
            work_dir = target if (os.path.isabs(target) or not work_dir) else os.path.join(work_dir, target)
    return work_dir


def _is_git_grep(tokens):
    """Return True if tokens invoke `git grep` (skipping git global options)."""
    idx = _git_subcommand_index(tokens)
    return idx >= 0 and _strip_quotes(tokens[idx]).lower() == 'grep'


def _extract_nested_shell_command(tokens):
    """Return the inner command string for bash -c, pwsh -Command, cmd /c, etc."""
    if not tokens:
        return None
    tool = _normalize_tool(tokens[0])
    if tool not in NESTED_SHELLS:
        return None
    for i in range(1, len(tokens) - 1):
        opt = _strip_quotes(tokens[i]).lower()
        is_posix_c = tool in {'sh', 'bash', 'zsh', 'dash', 'ksh'} and opt.startswith('-') and not opt.startswith('--') and 'c' in opt[1:]
        is_pwsh_c = tool in {'powershell', 'pwsh'} and opt in {'-c', '-command'}
        is_cmd_c = tool == 'cmd' and opt in {'/c', '/k'}
        if is_posix_c or is_pwsh_c or is_cmd_c:
            return ' '.join(_strip_quotes(t) for t in tokens[i + 1:])
    return None


def _has_unsafe_include_flag(tokens):
    """Return True if include/glob/type flags in tokens can match non-doc code files."""
    i = 1
    while i < len(tokens):
        tok = _strip_quotes(tokens[i])
        low = tok.lower()
        if low in INCLUDE_FLAGS and i + 1 < len(tokens):
            if _is_unsafe_include(tokens[i + 1]):
                return True
            i += 2
            continue
        if low.startswith('-g') and len(tok) > 2 and not low.startswith('--'):
            if _is_unsafe_include(tok[2:]):
                return True
            i += 1
            continue
        if low in ('-t', '--type') and i + 1 < len(tokens):
            if _strip_quotes(tokens[i + 1]).lower() not in DOC_TYPES:
                return True
            i += 2
            continue
        if tok.startswith('-t') and len(tok) > 2 and not low.startswith('--'):
            if tok[2:].lower() not in DOC_TYPES:
                return True
            i += 1
            continue
        if '=' in tok:
            flag, val = tok.split('=', 1)
            flag_low = flag.lower()
            if flag_low in INCLUDE_FLAGS and _is_unsafe_include(val):
                return True
            if flag_low == '--type' and val.strip().lower() not in DOC_TYPES:
                return True
        i += 1
    return False


def is_doc_command(cmd_str):
    # Scope comes from path operands only; a search term such as "docs" is not a path.
    scoped = False
    for segment in _split_outside_quotes(cmd_str, ('|',)):
        tokens = _unwrap_tokens(_split_command(segment))
        if not tokens:
            continue
        tool = _normalize_tool(tokens[0])
        if tool in LITERAL_PRINTERS:
            continue
        if _has_unsafe_include_flag(tokens):
            return False
        if _is_git_grep(tokens):
            grep_idx = _git_subcommand_index(tokens)
            git_dir = _git_work_dir(tokens)
            targets = _extract_search_targets(tokens[grep_idx:]) if grep_idx >= 0 else []
            if git_dir:
                if not targets:
                    targets = [git_dir]
                else:
                    targets = [
                        t if os.path.isabs(t) else os.path.normpath(os.path.join(git_dir, t))
                        for t in targets
                    ]
        else:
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
    cmd = (args.get('CommandLine') or args.get('command') or '').strip()
    if not cmd:
        return {"decision": "allow"}

    cleaned = _strip_herestrings(cmd)
    # Detect searches anywhere in command, including after cd, wrappers, and separators.
    subcmds = _split_outside_quotes(cleaned, ('&&', '||', ';', '\n'))
    for subcmd in subcmds:
        subcmd = subcmd.strip()
        if not subcmd:
            continue

        pipe_parts = [p.strip() for p in _split_outside_quotes(subcmd, ('|',)) if p.strip()]
        tools = []
        git_grep_flags = []
        for part in pipe_parts:
            tokens = _unwrap_tokens(_split_command(part))
            nested = _extract_nested_shell_command(tokens)
            if nested:
                nested_result = check_run_command({'CommandLine': nested})
                if nested_result.get('decision') == 'deny':
                    return nested_result
            tools.append(_normalize_tool(tokens[0]) if tokens else '')
            git_grep_flags.append(_is_git_grep(tokens))

        has_search_tool = any(t in SEARCH_TOOLS for t in tools) or any(git_grep_flags)
        if not has_search_tool:
            continue

        if len(pipe_parts) > 1 and (tools[-1] in SEARCH_TOOLS or git_grep_flags[-1]):
            if any(is_codebase_scan(p) for p in pipe_parts[:-1]):
                return _deny_message("MANDATORY CODE SEARCH GUARD: Direct search on codebase files via pipeline is restricted.")
            last_tokens = _unwrap_tokens(_split_command(pipe_parts[-1]))
            last_targets = _extract_search_targets(last_tokens)
            if all(t in LITERAL_PRINTERS for t in tools[:-1]) and not last_targets and not git_grep_flags[-1]:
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
