#!/bin/bash
set -euo pipefail

# Requires jq. This script is unwired by default; register it in your host hooks manually.
if ! command -v jq >/dev/null 2>&1; then
  echo "BLOCKED: jq is required by git-guardrails but not installed." >&2
  exit 2
fi

INPUT=$(cat)
if [ -z "$INPUT" ]; then
  echo "BLOCKED: empty hook payload." >&2
  exit 2
fi

if ! COMMAND=$(printf '%s' "$INPUT" | jq -er '.tool_input.command // empty'); then
  echo "BLOCKED: failed to parse hook payload JSON." >&2
  exit 2
fi

if [ -z "$COMMAND" ] || [ "$COMMAND" = "null" ]; then
  echo "BLOCKED: missing command in hook payload." >&2
  exit 2
fi

# Skip literal printer lines that never contain command separators.
if printf '%s' "$COMMAND" | grep -qE '^[[:space:]]*(echo|printf)[[:space:]]' && ! printf '%s' "$COMMAND" | grep -qE '[;&|`]|[$]\('; then
  exit 0
fi

# Match plain git, full-path git/git.exe, quoted/unquoted options, and nested shell strings.
ARG='("[^"]*"|'\''[^'\'']*'\''|[^[:space:]"'\'']+)'
GIT_OPT="(-[Cc][[:space:]]*${ARG}|--[a-z-]+([[:space:]]+${ARG}|=${ARG})?)"
GIT_PREFIX="(^|[;&|[:space:]\"'\`])([^[:space:];&|\"'\`]*[/\\\\])?git(\\.exe)?([[:space:]]+${GIT_OPT})*[[:space:]]+"
END='($|[[:space:]"'\''`;|&])'
DANGEROUS_PATTERNS=(
  "${GIT_PREFIX}push${END}"
  "${GIT_PREFIX}reset[[:space:]]+--(hard|merge)${END}"
  "${GIT_PREFIX}clean[[:space:]]+-[a-zA-Z]*f"
  "${GIT_PREFIX}branch[[:space:]]+-D${END}"
  "${GIT_PREFIX}checkout[[:space:]]+(--[[:space:]]+)?\\.${END}"
  "${GIT_PREFIX}restore[[:space:]]+((--worktree|--staged|-W|-S|--source=[^[:space:]]+)[[:space:]]+)*(--[[:space:]]+)?\\.${END}"
  "${GIT_PREFIX}stash[[:space:]]+(drop|clear)${END}"
)

for pattern in "${DANGEROUS_PATTERNS[@]}"; do
  if printf '%s' "$COMMAND" | grep -qE "$pattern"; then
    echo "BLOCKED: '$COMMAND' matches dangerous pattern '$pattern'. The user has prevented you from doing this." >&2
    exit 2
  fi
done

exit 0
