import { spawnSync } from "node:child_process"
import path from "node:path"

function parseJson(raw, label) {
  try {
    return JSON.parse(raw)
  } catch (error) {
    throw new Error(`${label} returned invalid JSON: ${error.message}`)
  }
}

export const BFlow = async ({ directory }) => ({
  "tool.execute.before": async (input, output) => {
    const names = { grep: "grep_search", bash: "run_command", shell: "run_command" }
    const name = names[input.tool]
    if (!name) return
    const args = output.args || {}
    const translated = name === "run_command"
      ? { CommandLine: args.command || "" }
      : { SearchPath: args.path || "", Includes: args.include ? [args.include] : [] }
    // ponytail: reuses antigravity.py JSON adapter to avoid duplicating guard loading logic.
    const guard = path.join(path.dirname(path.dirname(__BFLOW_RUNTIME__)), "adapters", "antigravity.py")
    const result = spawnSync(__BFLOW_PYTHON__, [guard], {
      input: JSON.stringify({ workspace: directory, toolCall: { name, args: translated } }),
      encoding: "utf8",
      timeout: 15000,
    })
    if (result.error) throw new Error(`B-flow guard failed: ${result.error.message}`)
    if (result.status !== 0) throw new Error(`B-flow guard failed: ${result.stderr}`)
    const decision = parseJson(result.stdout, "B-flow guard")
    if (decision.decision !== "allow") throw new Error(decision.reason || "B-flow requires confirmation")
  },
  "chat.message": async (input, output) => {
    const prompt = (output.parts || []).filter((part) => part.type === "text").map((part) => part.text).join("\n")
    const runtime = __BFLOW_RUNTIME__
    const result = spawnSync(__BFLOW_PYTHON__, [runtime], {
      input: JSON.stringify({ prompt, workspace: directory }),
      encoding: "utf8",
      timeout: 15000,
      env: {
        ...process.env,
        BUILD_MATE_BFLOW_SESSION_ID: input.sessionID || "",
        BUILD_MATE_BFLOW_TURN_ID: input.messageID || "",
      },
    })
    if (result.error) throw new Error(`B-flow hook failed: ${result.error.message}`)
    if (result.status !== 0) throw new Error(`B-flow hook failed: ${result.stderr}`)
    const data = parseJson(result.stdout, "B-flow hook")
    const text = (data.injectSteps || []).map((item) => item.ephemeralMessage).filter(Boolean).join("\n\n")
    if (text) output.parts.push({ type: "text", text, synthetic: true })
  },
})
