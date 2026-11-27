#!/usr/bin/env python3
"""
PreInvocation Hook: Agent Memory Context Preservation Guard
Instructs AI agents to persist important, durable context (architectural decisions,
solutions, gotchas, review findings) using agentmemory after completing tasks.
"""

import sys
import json

MEMORY_DIRECTIVE = (
    "🧠 MANDATORY AGENT MEMORY PERSISTENCE:\n"
    "When you complete ANY task, bug fix, architectural decision, code review, or refactoring:\n"
    "1. You MUST call agentmemory's `memory_save` tool to persist durable knowledge.\n"
    "2. Save ONLY essential facts, decisions, gotchas, and project conventions.\n"
    "3. DO NOT save full transcripts, raw diff dumps, or conversational filler.\n"
    "4. Use appropriate categories ('decision', 'fact', 'fix', 'rule') with clear concept tags."
)

def main():
    try:
        raw_input = sys.stdin.read()
        payload = json.loads(raw_input) if raw_input.strip() else {}
    except Exception:
        payload = {}

    output = {
        "injectSteps": [
            {
                "ephemeralMessage": MEMORY_DIRECTIVE
            }
        ]
    }
    print(json.dumps(output))

if __name__ == "__main__":
    main()

