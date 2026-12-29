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

GIT_PREFIX='(^|[;&|[:space:]])git([[:space:]]+-[Cc][[:space:]]+[^[:space:]]+|[[:space:]]+--[a-z-]+(=[^[:space:]]+)?)*[[:space:]]+'
DANGEROUS_PATTERNS=(
  "${GIT_PREFIX}push([[:space:]]|$)"
  "${GIT_PREFIX}reset[[:space:]]+--(hard|merge)([[:space:]]|$)"
  "${GIT_PREFIX}clean[[:space:]]+-[a-zA-Z]*f"
  "${GIT_PREFIX}branch[[:space:]]+-D([[:space:]]|$)"
  "${GIT_PREFIX}checkout[[:space:]]+\.($|[[:space:]])"
  "${GIT_PREFIX}restore[[:space:]]+\.($|[[:space:]])"
  "${GIT_PREFIX}stash[[:space:]]+(drop|clear)([[:space:]]|$)"
)

for pattern in "${DANGEROUS_PATTERNS[@]}"; do
  if printf '%s' "$COMMAND" | grep -qE "$pattern"; then
    echo "BLOCKED: '$COMMAND' matches dangerous pattern '$pattern'. The user has prevented you from doing this." >&2
    exit 2
  fi
done

exit 0
