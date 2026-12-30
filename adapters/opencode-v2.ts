import { Plugin } from "@opencode/plugin"
import { spawnSync } from "node:child_process"
import path from "node:path"

function parseJson(raw: string): Record<string, any> | null {
  try {
    return JSON.parse(raw)
  } catch {
    return null
  }
}

export default Plugin.define({
  id: "bflow-framework",
  setup(ctx) {
    const directory = ctx.location.directory || process.cwd()
    const runtime = __BFLOW_RUNTIME__
    const python = __BFLOW_PYTHON__
    // ponytail: reuses antigravity.py JSON adapter to avoid duplicating guard loading logic.
    const guard = path.join(path.dirname(path.dirname(runtime)), "adapters", "antigravity.py")
    const prompts = ctx.session.hook("prompt", async (event) => {
      const e = event as unknown as {
        sessionID?: string
        messageID?: string
        cwd?: string
        workspace?: string
        prompt?: { text?: string; parts?: Array<{ type: string; text: string; synthetic?: boolean }> }
      }
      const session = e.sessionID ? await ctx.session.get({ sessionID: e.sessionID }).catch(() => null) : null
      const location = session?.location as unknown as { directory?: string } | undefined
      const result = spawnSync(python, [runtime], {
        input: JSON.stringify({ prompt: e.prompt?.text || "", workspace: e.cwd || e.workspace || location?.directory || directory }),
        encoding: "utf8",
        timeout: 15000,
        env: {
          ...process.env,
          BFLOW_SESSION_ID: e.sessionID || "",
          BFLOW_TURN_ID: e.messageID || "",
        },
      })
      if (result.error) throw new Error(`B-flow hook failed: ${result.error.message}`)
      if (result.status !== 0) throw new Error(`B-flow hook failed: ${result.stderr}`)
      const data = parseJson(result.stdout)
      if (!data) throw new Error("B-flow hook returned invalid JSON")
      const text = (data.injectSteps || []).map((item: { ephemeralMessage?: string }) => item.ephemeralMessage).filter(Boolean).join("\n\n")
      if (text && e.prompt) {
        // ponytail: prefer parts[] when exposed; fallback avoids direct assignment when only text exists.
        if (Array.isArray(e.prompt.parts)) {
          e.prompt.parts.push({ type: "text", text, synthetic: true })
        } else {
          Object.assign(e.prompt, { text: `${e.prompt.text || ""}\n\n${text}` })
        }
      }
    })
    const permissions = ctx.permission.hook("evaluate", (event) => {
      const e = event as unknown as {
        action?: string
        resources?: string[]
        includes?: string[]
        cwd?: string
        workspace?: string
        effect?: string
        message?: string
      }
      const names: Record<string, string> = { grep: "grep_search", bash: "run_command", shell: "run_command" }
      const name = names[String(e.action || "")]
      const resources = Array.isArray(e.resources) ? e.resources : []
      if (e.effect === "deny" || !name || resources.length === 0) return
      for (const resource of resources) {
        if (!resource) continue
        // ponytail: bare "*" bash probe is not an executable command; keep guarding grep "*".
        if (resource === "*" && name === "run_command") continue
        const translated =
          name === "run_command"
            ? { CommandLine: resource }
            : {
                SearchPath: resource,
                ...(Array.isArray(e.includes) ? { Includes: e.includes } : {}),
              }
        const result = spawnSync(python, [guard], {
          input: JSON.stringify({ workspace: e.cwd || e.workspace || directory, toolCall: { name, args: translated } }),
          encoding: "utf8",
          timeout: 15000,
        })
        if (result.error) {
          e.effect = "ask"
          e.message = `B-flow guard failed: ${result.error.message}`
          return
        }
        if (result.status !== 0) {
          e.effect = "ask"
          e.message = `B-flow guard failed: ${result.stderr}`
          return
        }
        const decision = parseJson(result.stdout)
        if (!decision) {
          e.effect = "ask"
          e.message = "B-flow guard returned invalid JSON"
          return
        }
        if (decision.decision !== "allow") {
          e.effect = decision.decision === "deny" ? "deny" : "ask"
          e.message = decision.reason || "B-flow requires confirmation"
          return
        }
      }
    })
    return () => {
      void prompts.then((registration) => registration.dispose())
      void permissions.then((registration) => registration.dispose())
    }
  },
})
