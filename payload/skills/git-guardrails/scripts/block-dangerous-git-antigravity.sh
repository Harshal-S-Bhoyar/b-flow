#!/bin/bash
set -euo pipefail

# Requires jq. This script is unwired by default; register it in your host hooks manually.
deny_json() {
  local reason="$1"
  if command -v jq >/dev/null 2>&1; then
    jq -n --arg reason "$reason" '{"decision": "deny", "reason": $reason}'
  else
    printf '{"decision":"deny","reason":"%s"}\n' "$reason"
  fi
}

if ! command -v jq >/dev/null 2>&1; then
  deny_json "BLOCKED: jq is required by git-guardrails but not installed."
  exit 0
fi

INPUT=$(cat)
if [ -z "$INPUT" ]; then
  deny_json "BLOCKED: empty hook payload; failing closed."
  exit 0
fi

if ! COMMAND=$(printf '%s' "$INPUT" | jq -er '.toolCall.args.CommandLine // .tool_input.command // empty'); then
  deny_json "BLOCKED: malformed hook payload JSON; failing closed."
  exit 0
fi

if [ -z "$COMMAND" ] || [ "$COMMAND" = "null" ]; then
  echo '{"decision":"allow"}'
  exit 0
fi

# Skip literal printer lines that never contain command separators.
if printf '%s' "$COMMAND" | grep -qE '^[[:space:]]*(echo|printf)[[:space:]]' && ! printf '%s' "$COMMAND" | grep -qE '[;&|`]|[$]\('; then
  echo '{"decision":"allow"}'
  exit 0
fi

# Match plain git, full-path git/git.exe, quoted/unquoted options, and nested shell strings.
ARG='("[^"]*"|'\''[^'\'']*'\''|[^[:space:]"'\'']+)'
GIT_OPT="(-[Cc][[:space:]]*${ARG}|--[a-z-]+([[:space:]]+${ARG}|=${ARG})?)"
GIT_PREFIX="(^|[;&|[:space:]\"'\`])([^[:space:];&|\"'\`]*[/\\\\])?git(\\.exe)?([[:space:]]+${GIT_OPT})*[[:space:]]+"
END='($|[[:space:]"'\''`;|&])'

# Explicit human-readable destructive git patterns.
DANGEROUS_PATTERNS=(
  "${GIT_PREFIX}push${END}"
  "${GIT_PREFIX}reset[[:space:]]+--hard${END}"
  "${GIT_PREFIX}reset[[:space:]]+--merge${END}"
  "${GIT_PREFIX}clean[[:space:]]+-[a-zA-Z]*f"
  "${GIT_PREFIX}branch[[:space:]]+-D${END}"
  "${GIT_PREFIX}checkout[[:space:]]+(--[[:space:]]+)?\\.${END}"
  "${GIT_PREFIX}restore[[:space:]]+((--worktree|--staged|-W|-S|--source=[^[:space:]]+)[[:space:]]+)*(--[[:space:]]+)?\\.${END}"
  "${GIT_PREFIX}stash[[:space:]]+drop${END}"
  "${GIT_PREFIX}stash[[:space:]]+clear${END}"
)

for pattern in "${DANGEROUS_PATTERNS[@]}"; do
  if printf '%s' "$COMMAND" | grep -qE "$pattern"; then
    REASON="BLOCKED: '$COMMAND' matches dangerous pattern '$pattern'. Destructive git operations are restricted by git-guardrails."
    if printf '%s' "$INPUT" | jq -e '.tool_input' >/dev/null 2>&1; then
      echo "$REASON" >&2
      exit 2
    fi
    deny_json "$REASON"
    exit 0
  fi
done

echo '{"decision":"allow"}'
exit 0
