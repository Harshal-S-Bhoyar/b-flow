import { Plugin } from "@opencode/plugin"
import { spawnSync } from "node:child_process"
import path from "node:path"

export default Plugin.define({
  id: "bflow-framework",
  setup(ctx) {
    const directory = ctx.location.directory || process.cwd()
    const runtime = __BFLOW_RUNTIME__
    const python = __BFLOW_PYTHON__
    const guard = path.join(path.dirname(path.dirname(runtime)), "adapters", "antigravity.py")
    const prompts = ctx.session.hook("prompt", async (event) => {
      const e = event as unknown as { sessionID?: string; messageID?: string; cwd?: string; workspace?: string; prompt?: { text?: string } }
      const session = e.sessionID ? await ctx.session.get({ sessionID: e.sessionID }).catch(() => null) : null
      const location = session?.location as unknown as { directory?: string } | undefined
      const result = spawnSync(python, [runtime], {
        input: JSON.stringify({ prompt: e.prompt?.text || "", workspace: e.cwd || e.workspace || location?.directory || directory }), encoding: "utf8",
        env: { ...process.env, BUILD_MATE_BFLOW_TURN_ID: e.messageID ? `${e.sessionID || ""}:${e.messageID}` : "" },
      })
      if (result.status !== 0) throw new Error(`B-flow hook failed: ${result.stderr}`)
      const data = JSON.parse(result.stdout)
      const text = (data.injectSteps || []).map((item: { ephemeralMessage?: string }) => item.ephemeralMessage).filter(Boolean).join("\n\n")
      if (text && e.prompt) e.prompt.text = `${e.prompt.text || ""}\n\n${text}`
    })
    const permissions = ctx.permission.hook("evaluate", (event) => {
      const e = event as unknown as { action?: string; resources?: string[]; cwd?: string; workspace?: string; effect?: string; message?: string }
      const names: Record<string, string> = { grep: "grep_search", bash: "run_command", shell: "run_command" }
      const name = names[String(e.action || "")]
      const resource = e.resources?.[0]
      if (e.effect === "deny" || !name || !resource || resource === "*") return
      const translated = name === "run_command" ? { CommandLine: resource } : { SearchPath: resource }
      const result = spawnSync(python, [guard], {
        input: JSON.stringify({ workspace: e.cwd || e.workspace || directory, toolCall: { name, args: translated } }), encoding: "utf8",
      })
      if (result.status !== 0) {
        e.effect = "ask"
        e.message = `B-flow guard failed: ${result.stderr}`
        return
      }
      const decision = JSON.parse(result.stdout)
      if (decision.decision !== "allow") {
        e.effect = decision.decision === "deny" ? "deny" : "ask"
        e.message = decision.reason || "B-flow requires confirmation"
      }
    })
    return () => {
      void prompts.then((registration) => registration.dispose())
      void permissions.then((registration) => registration.dispose())
    }
  },
})
