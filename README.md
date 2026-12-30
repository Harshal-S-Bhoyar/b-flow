# B-flow Framework

B-flow is a six-stage development workflow for OpenCode, Antigravity, and Codex. One installation registers B-flow in the current user's agent configuration. The workflow follows the workspace each agent opens, and progress for each workspace is stored under the user's B-flow installation.

## Install

### 1. Check prerequisites

Install Git, Bun 1.4.2 or newer, Python 3.11 or newer, and the AI agent you want to use: Codex, OpenCode, or Antigravity. Check Git and Python in a terminal:

```sh
git --version
python3 --version
bun --version
```

Use a Python 3.11+ executable for the commands below. The installer uses Python's standard library, so there is no `pip install` step for B-flow. Host integration has been tested on macOS and Windows (`codex`, `opencode`, `antigravity`). Linux host integration has not yet been verified.

### 2. Clone and install

```sh
git clone https://github.com/Harshal-S-Bhoyar/b-flow.git
cd b-flow
python3 install.py
```

The final command installs B-flow for the current user and configures all three supported agents. It downloads and builds a pinned gstack runtime in an isolated temporary profile, then installs it under `~/.claude/skills/gstack`. The initial install requires network access and can take several minutes. Existing unmanaged gstack installations are preserved and reported as conflicts. To configure selected agents, replace the final command with one or more `--host` options:

```sh
python3 install.py --host codex --host opencode
```

Available host names are `codex`, `opencode`, and `antigravity`. The installer prints the runtime location, registration results, and any existing entries it preserved.

Optional single-command flags:

- By default (when `--home` is not used), `python3 install.py` checks framework CLI dependencies (`git`, `bash`, `bun >= 1.4.2`, `node`, `jq`, `ffmpeg`, `betterleaks`, `code-review-graph`, `graphify` via PyPI `graphifyy`), installs any missing ones, and upgrades any that fall below their required version without editing your permanent `PATH`. Python `< 3.11` cannot self-upgrade while running and prints the OS upgrade command instead.
- `python3 install.py --no-tools` skips automatic CLI install/upgrade (useful for offline or config-only runs).
- `python3 install.py --with-tools` forces CLI install/upgrade even when `--home` is set.
- `python3 install.py --with-browser` also downloads or checks gstack Chromium during installation.
- `python3 install.py --check` runs a read-only check of the installed runtime, host configs, gstack runtime, and CLI tool versions.

### Install or repair gstack separately

To retry only the gstack runtime after fixing an installation error, run:

```sh
python3 install.py --gstack-only
```

The runtime includes the gstack preamble and browser tools. Chromium is downloaded when a browser skill first runs. To set it up or check it ahead of time, run:

```sh
python3 install.py --gstack-browser
```

The browser setup requires network access. An existing gstack directory not installed by B-flow is preserved and reported; inspect it before choosing how to resolve the conflict.

### 3. Restart and complete setup

Restart the agents so they reload their configuration. In Codex, review and trust the B-flow hooks in **Settings → Hooks** or `/hooks` when prompted. Follow any trust or authentication prompts in your agent. Run the handoff command printed by the installer to review integration setup. Context7 uses OAuth. Stitch, CodeRabbit, AgentMemory, and other services may require separate installations or accounts; see [the component inventory](manifest.json).

### Install with an AI agent

Give Codex, OpenCode, or Antigravity a prompt like this, replacing the host name if needed:

> Clone `https://github.com/Harshal-S-Bhoyar/b-flow.git`, check that Python 3.11 or newer is available, and run `python3 install.py --host codex` from the cloned directory. Run the handoff command printed by the installer, report any integrations that need my authentication or setup, and tell me how to review the hooks.

Ask the agent to omit `--host codex` to configure all three hosts. Review the installer's output and complete any account or trust prompts in the agent.

| Agent | User configuration |
| --- | --- |
| OpenCode | `$XDG_CONFIG_HOME/opencode` or `~/.config/opencode` |
| Antigravity | `~/.gemini/config`, shared by the App and CLI |
| Codex | `$CODEX_HOME` or `~/.codex` for hooks and MCPs, and `~/.agents/skills` for the shared skill |

The shared runtime is installed in `~/.local/share/bflow-framework`. Running the installer again updates its own files and reports conflicts with existing registrations. The installer keeps existing MCP entries when their IDs or known aliases match.

The OpenCode adapter uses the installed CLI's major version to select its hook API. It prepares the V2 adapter if the CLI is unavailable during installation. Rerun the installer after installing OpenCode so it can confirm the version.

## Install the gstack runtime

The `gstack-qa` and `gstack-test-audit` skills require the separate gstack runtime. Install Git, Bash, and Bun 1.4.2 or newer, then run this command from the cloned B-flow directory:

```sh
python3 gstack_runtime.py --host codex
```

Choose `opencode` or `antigravity` for another host. The script downloads a pinned gstack revision and builds it in an isolated profile. It preserves an existing gstack installation and reports a conflict. For browser-based QA, install Chromium by running:

```sh
~/.claude/skills/gstack/bin/gstack-browser-ensure
```

The runtime setup requires internet access. The browser setup may also run on first use of a browser skill.

## Use B-flow

In a chat within the workspace, type one of these stage names as the first word of the prompt:

1. `b-preplan` agrees the scope and acceptance checks.
2. `b-plan` drafts the implementation plan.
3. `b-plan-review` stress-tests the plan.
4. `b-implement` implements the agreed work.
5. `b-test` verifies acceptance checks and can be repeated.
6. `b-review-refactor` reviews the work and can return to verification.

Type `b-flow status` to see progress. From a terminal, or from another agent with shell access, the same runtime can print a stage brief:

```sh
python3 ~/.local/share/bflow-framework/runtime/bflow_hook.py --stage b-preplan --workspace "$PWD"
python3 ~/.local/share/bflow-framework/runtime/bflow_hook.py --status --workspace "$PWD"
```

## Have the native agent adapt the setup

Tell the native agent to load the **b-flow** skill and follow its adaptation brief. In OpenCode you can invoke `/b-flow`. You can also print the brief and paste it into any agent:

```sh
python3 ~/.local/share/bflow-framework/runtime/bflow_hook.py --handoff
```

The brief includes the installation receipt, workflow stage dependencies, and instructions for adapting the hooks, skills, commands, plugins, and MCP integrations. The [component inventory](manifest.json) specifies which items ship with the framework and which use an upstream install, host extension catalog, or personal account.

The installer registers Context7 for OAuth and registers the graph MCP when `code-review-graph` or `uvx` is available. Other authenticated and catalog-provided integrations include Stitch, CodeRabbit, AgentMemory, Gravitas, and Codex's bundled tools. Complete those from the selected agent using its own setup and credentials.

## Check OpenCode discovery

After installation, reload OpenCode and run these commands from the project directory:

```sh
opencode api get /api/agent --param location="$PWD"
opencode api get /api/skill --param location="$PWD"
```

The lists should include `egm-design` and `b-flow`, respectively (if you have an existing custom `b-flow` skill, the installer preserves it). Pass `--param location="$PWD"` on OpenCode v2 so the server queries your workspace instead of a default directory. If the server is starting, wait a few seconds for it to finish loading and check again. Use the `api` command to connect through OpenCode rather than making an unauthenticated HTTP request. [OpenCode API documentation](https://opencode.ai/docs/build/api)

## Verify on a disposable profile

```sh
test_home="$(mktemp -d)"
python3 install.py --home "$test_home"
python3 -m unittest discover -s tests -v
```

`--home` isolates generated configuration and ignores `CODEX_HOME` and `XDG_CONFIG_HOME` from your shell. The tests use isolated homes and workspaces, and exercise the native adapter payloads without contacting external MCPs.
