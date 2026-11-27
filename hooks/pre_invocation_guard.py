#!/usr/bin/env python3
"""
PreInvocation Hook: Graph Search Directive
Injects an ephemeral guidance message reminding agents to use
code-review-graph or graphify when searching or exploring code.
"""

import sys
import json

def main():
    message = (
        "🔍 KNOWLEDGE GRAPH POLICY: Whenever searching, exploring, or tracing relationships "
        "in the codebase, you MUST use code-review-graph MCP tools "
        "(semantic_search_nodes_tool, query_graph_tool, get_review_context_tool, get_impact_radius_tool) "
        "or graphify (query_graph or `graphify query`) instead of raw text grep."
    )

    output = {
        "injectSteps": [
            {
                "ephemeralMessage": message
            }
        ]
    }
    print(json.dumps(output))

if __name__ == '__main__':
    main()
