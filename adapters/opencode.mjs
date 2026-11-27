import { spawnSync } from "node:child_process"
import path from "node:path"

export const BFlow = async ({ directory }) => ({
  "tool.execute.before": async (input, output) => {
    const names = { grep: "grep_search", bash: "run_command", shell: "run_command" }
    const name = names[input.tool]
    if (!name) return
    const args = output.args || {}
    const translated = name === "run_command" ? { CommandLine: args.command || "" } : { SearchPath: args.path || "", Includes: args.include ? [args.include] : [] }
    const guard = path.join(path.dirname(path.dirname(__BFLOW_RUNTIME__)), "adapters", "antigravity.py")
    const result = spawnSync(__BFLOW_PYTHON__, [guard], {
      input: JSON.stringify({ workspace: directory, toolCall: { name, args: translated } }), encoding: "utf8",
    })
    if (result.status !== 0) throw new Error(`B-flow guard failed: ${result.stderr}`)
    const decision = JSON.parse(result.stdout)
    if (decision.decision !== "allow") throw new Error(decision.reason || "B-flow requires confirmation")
  },
  "chat.message": async (input, output) => {
    const prompt = (output.parts || []).filter((part) => part.type === "text").map((part) => part.text).join("\n")
    const runtime = __BFLOW_RUNTIME__
    const result = spawnSync(__BFLOW_PYTHON__, [runtime], {
      input: JSON.stringify({ prompt, workspace: directory }),
      encoding: "utf8",
      env: { ...process.env, BUILD_MATE_BFLOW_SESSION_ID: input.sessionID || "", BUILD_MATE_BFLOW_TURN_ID: input.messageID || "" },
    })
    if (result.status !== 0) throw new Error(`B-flow hook failed: ${result.stderr}`)
    const data = JSON.parse(result.stdout)
    const text = (data.injectSteps || []).map((item) => item.ephemeralMessage).filter(Boolean).join("\n\n")
    if (text) output.parts.push({ type: "text", text, synthetic: true })
  },
})
