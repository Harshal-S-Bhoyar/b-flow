#!/usr/bin/env python3
"""
b-flow workflow injector.

Two modes:

1. Hook mode (stdin): reads a PreInvocation payload, detects a b-flow hook
   name in `lastUserInput`, and emits {"injectSteps": [...]} for Antigravity.
2. CLI mode: `--stage b-preplan` prints the same stage contract for any
   harness (used by the b-flow skill in OpenCode and for manual runs).

The stage data lives in ../b-flow-config.json. Do not duplicate it here.
"""

import argparse
try:
    import fcntl

    def _lock_file(f):
        fcntl.flock(f, fcntl.LOCK_EX)

    def _unlock_file(f):
        fcntl.flock(f, fcntl.LOCK_UN)
except ImportError:
    try:
        import msvcrt

        def _lock_file(f):
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)

        def _unlock_file(f):
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    except ImportError:
        def _lock_file(f):
            pass

        def _unlock_file(f):
            pass
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit("B-flow requires Python 3.11 or newer.")

CONFIG_PATH = Path(__file__).resolve().parent / "b-flow-config.json"
CONFIG = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

STEPS = [s["hook"] for s in CONFIG["steps"]]
STEP_CONFIG = {s["hook"]: s for s in CONFIG["steps"]}
CONTEXT_FILES = CONFIG.get("contextFiles", [])
FALLBACKS = CONFIG.get("fallbacks", {})
FRONTEND_DIRS = CONFIG.get("frontendDirs", [])


# ─── State ────────────────────────────────────────────────────────────────────

def _now():
    return datetime.now(timezone.utc).isoformat()


def state_path(workspace):
    root = Path(__file__).resolve().parent.parent / "state"
    workspace_key = hashlib.sha256(str(Path(workspace).resolve()).encode()).hexdigest()
    return root / workspace_key / "workflow.json"


def load_state(workspace):
    path = state_path(workspace)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def save_state(workspace, state):
    path = state_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".json.tmp.{os.getpid()}")
    try:
        tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def create_state(step, phase=""):
    now = _now()
    iterations = {"b-test": 0, "b-review-refactor": 0}
    # Starting directly on a repeatable stage counts as its first run.
    if step in iterations:
        iterations[step] = 1
    return {
        "workflow": "b-flow",
        "currentStep": step,
        "phase": phase,
        "startedAt": now,
        "updatedAt": now,
        "completedSteps": [],
        "iterations": iterations,
    }


def advance_state(state, step, phase=None):
    prev = state.get("currentStep")
    if prev and prev != step and not STEP_CONFIG.get(prev, {}).get("repeatable"):
        completed = state.setdefault("completedSteps", [])
        if prev not in completed:
            completed.append(prev)

    state["workflow"] = "b-flow"
    state["currentStep"] = step
    if phase:
        state["phase"] = phase
    if STEP_CONFIG[step].get("repeatable"):
        iterations = state.setdefault("iterations", {})
        iterations[step] = iterations.get(step, 0) + 1
    state["updatedAt"] = _now()
    return state


# ─── Detection ────────────────────────────────────────────────────────────────

def detect_hook(user_input):
    """Return a hook name, '__status__', or None."""
    if not user_input:
        return None
    text = user_input.strip().lower()

    for step in STEPS:
        pattern = r"^/?" + re.escape(step) + r"(?![a-z0-9-])(.*)$"
        match = re.match(pattern, text, re.DOTALL)
        if match:
            rest = match.group(1).strip()
            # Ignore conversational questions/bug mentions when not explicitly slash-invoked.
            if not text.startswith("/") and rest and (
                rest.endswith("?")
                or re.search(r"\b(is not working|isn't working|doesn't work|does not work|why|what is|how does)\b", rest)
            ):
                return None
            return step

    if re.search(r"^/?b-flow(?![a-z0-9-])", text):
        if re.search(r"\b(status|where|help)\b", text) or text.strip() in ("b-flow", "/b-flow"):
            return "__status__"
    return None


def extract_phase(user_input):
    match = re.search(r"phase[\s_-]*(\d+)", (user_input or "").lower())
    return f"phase-{match.group(1)}" if match else None


FRONTEND_SIGNAL = re.compile(
    r"\b(frontend|front-end|front end|ui|ux|user interface|landing page|web page|"
    r"screen|component|layout|responsive|tailwind|css|react|next\.?js|"
    r"design system|dashboard|modal|form|button)\b",
    re.I,
)


def detect_frontend(user_input, workspace):
    """True when the task looks like frontend work by wording or configured frontend dirs."""
    if user_input and FRONTEND_SIGNAL.search(user_input):
        return True
    if not FRONTEND_DIRS:
        return False
    try:
        result = subprocess.run(
            ["git", "-C", str(workspace), "status", "--porcelain", "--", *FRONTEND_DIRS],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return bool(result.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return False


# ─── Message builders ─────────────────────────────────────────────────────────

def get_next_step(current):
    return STEP_CONFIG.get(current, {}).get("next")


def _progress(step, state):
    completed = set(state.get("completedSteps", []))
    parts = []
    for name in STEPS:
        if name == step:
            parts.append(f"**[{name}]**")
        elif name in completed:
            parts.append(f"~~{name}~~")
        else:
            parts.append(name)
    return " → ".join(parts)


def _agent_line(agent):
    fallback = FALLBACKS.get(agent)
    if fallback:
        return f"- `{agent}` (if unavailable: `{fallback}`)"
    return f"- `{agent}`"


def _mcp_line(mcp, optional):
    return f"- `{mcp}`" + (" (optional — skip if not configured)" if mcp in optional else "")


def build_injection(step, workspace, state, frontend=False):
    config = STEP_CONFIG[step]
    optional = config.get("optionalMcp", [])

    lines = [
        f"## 🔄 b-flow → **{config['title']}** (`{step}`)",
        "",
        f"Progress: {_progress(step, state)}",
        "",
    ]

    if config.get("repeatable"):
        iteration = state.get("iterations", {}).get(step, 1)
        lines += [f"🔁 Iteration #{iteration}", ""]

    phase = state.get("phase")
    if phase:
        lines += [f"**Phase:** `{phase}`", ""]

    lines += [f"**Goal:** {config['goal']}", ""]

    lines += ["### Skills to activate:"]
    lines += [f"- `{skill}`" for skill in config["skills"]]
    lines += [""]

    lines += ["### Agents to invoke:"]
    lines += [_agent_line(agent) for agent in config["agents"]]
    lines += [""]

    lines += ["### MCP tools to use:"]
    lines += [_mcp_line(mcp, optional) for mcp in config["mcp"]]
    lines += [""]

    frontend_addons = config.get("conditional", {}).get("frontend")
    if frontend_addons:
        if frontend:
            cond_optional = set(frontend_addons.get("optionalMcp", []))
            lines += ["### Frontend add-ons (frontend work detected):"]
            lines += ["- Skills: " + ", ".join(f"`{s}`" for s in frontend_addons["skills"])]
            lines += ["- MCP: " + ", ".join(
                _mcp_line(mcp, cond_optional).removeprefix("- ")
                for mcp in frontend_addons["mcp"]
            )]
            lines += [f"- {text}" for text in frontend_addons["instructions"]]
            lines += [""]
        else:
            lines += [
                "### Frontend add-ons: not activated (no frontend signal)",
                "- Re-run with `--frontend` if this phase touches frontend files.",
                "",
            ]

    notes = CONFIG.get("harnessNotes", [])
    if notes:
        lines += ["### Harness fallbacks:"]
        lines += [f"- {note}" for note in notes]
        lines += [""]

    lines += ["### Context files to read:"]
    for rel in CONTEXT_FILES:
        full = os.path.join(workspace, rel)
        marker = "" if os.path.exists(full) else "  [missing]"
        lines += [f"- `{full}`{marker}"]
    lines += [""]

    lines += ["### Instructions:"]
    lines += [f"{i}. {text}" for i, text in enumerate(config["instructions"], 1)]
    lines += [""]

    next_step = get_next_step(step)
    if next_step:
        next_title = STEP_CONFIG[next_step]["title"]
        lines += ["---", f"📌 **Next step:** `{next_step}` ({next_title})"]
        if config.get("nextNote"):
            lines += [config["nextNote"]]
    else:
        lines += ["---", "📌 **Workflow complete.** No next hook."]

    return "\n".join(lines)


def build_status_message(state, workspace=None):
    if not state:
        return (
            "## b-flow Status\n\n"
            "No active workflow. Start one by typing a hook name:\n"
            "`b-preplan`, `b-plan`, `b-plan-review`, `b-implement`, `b-test`, `b-review-refactor`"
        )

    current = state.get("currentStep", "none")
    title = STEP_CONFIG.get(current, {}).get("title", "")
    lines = [
        "## b-flow Status",
        "",
        f"**Phase:** `{state.get('phase') or 'not set'}`",
        f"**Current step:** `{current}`" + (f" — {title}" if title else ""),
        f"**Started:** {state.get('startedAt', 'unknown')}",
        f"**Updated:** {state.get('updatedAt', 'unknown')}",
        "",
        "**Completed steps:**",
    ]
    completed = state.get("completedSteps", [])
    lines += [f"- ✅ `{s}`" for s in completed] or ["- (none yet)"]

    iterations = state.get("iterations", {})
    active = {k: v for k, v in iterations.items() if v > 0}
    if active:
        lines += ["", "**Iterations:**"]
        lines += [f"- `{k}`: {v} run(s)" for k, v in active.items()]

    next_step = get_next_step(current)
    if next_step:
        lines += ["", f"**Next:** `{next_step}` ({STEP_CONFIG[next_step]['title']})"]

    return "\n".join(lines)


# ─── Activation ───────────────────────────────────────────────────────────────

def _activate(step, workspace, phase=None, frontend=False):
    state = load_state(workspace)
    session = os.environ.get("BUILD_MATE_BFLOW_SESSION_ID", "")
    turn = os.environ.get("BUILD_MATE_BFLOW_TURN_ID", "")
    turn_key = f"{session}:{turn}" if turn else ""
    if turn_key and state and state.get("_codex_turn") == turn_key and state.get("currentStep") == step:
        return build_injection(step, workspace, state, frontend)
    # b-preplan starts a fresh cycle (both bare b-preplan and a new phase).
    if state is not None and step == "b-preplan" and (not phase or state.get("phase") != phase):
        state = None
    if state is None:
        state = create_state(step, phase or "")
    else:
        state = advance_state(state, step, phase)
    if turn_key:
        state["_codex_turn"] = turn_key
    save_state(workspace, state)
    return build_injection(step, workspace, state, frontend)


def activate(step, workspace, phase=None, frontend=False):
    lock_path = state_path(workspace).with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    # Binary mode is required for byte-range locking (msvcrt.locking) on Windows.
    with lock_path.open("a+b") as lock:
        _lock_file(lock)
        try:
            return _activate(step, workspace, phase, frontend)
        finally:
            _unlock_file(lock)


def _workspace_from_payload(payload):
    paths = payload.get("workspacePaths") or payload.get("workspace_paths") or []
    if isinstance(paths, list) and paths:
        return paths[0]
    if isinstance(paths, str) and paths:
        return paths
    return payload.get("workspace") or os.getcwd()


# ─── Entry points ─────────────────────────────────────────────────────────────

def run_hook():
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            print(json.dumps({}))
            return

        payload = json.loads(raw)
        user_input = (
            payload.get("lastUserInput")
            or payload.get("userInput")
            or payload.get("prompt")
            or ""
        )
        workspace = _workspace_from_payload(payload)
        hook = detect_hook(user_input)

        if not hook:
            print(json.dumps({}))
            return

        if hook == "__status__":
            message = build_status_message(load_state(workspace), workspace)
        else:
            flag = payload.get("frontend")
            frontend = flag is True or (
                isinstance(flag, str) and flag.strip().lower() in ("1", "true", "yes", "frontend")
            )
            frontend = frontend or detect_frontend(user_input, workspace)
            message = activate(hook, workspace, extract_phase(user_input), frontend)

        print(json.dumps({"injectSteps": [{"ephemeralMessage": message}]}))
    except Exception as exc:
        # Fail open: a broken injector must not block the agent.
        print(f"B-flow hook failed: {exc}", file=sys.stderr)
        print(json.dumps({}))


def handoff(host=None):
    root = Path(__file__).resolve().parent.parent
    manifest = root / "manifest.json"
    print("B-flow integration handoff")
    report = root / "install-report.json"
    if report.exists():
        for line in json.loads(report.read_text(encoding="utf-8")).get("results", []):
            print(line)
    print("Use native host extension points and preserve existing user configuration.")
    print("Install or connect missing integrations using their documented setup; never copy credentials.")
    print(f"Portable guard scripts: {root / 'hooks'}")
    print(f"Native adapters: {root / 'adapters'}; use host event documentation to connect any unsupported hooks.")
    print("Adaptation steps: verify the host's native hook API; install authorized assets; test in a disposable workspace; report missing components, trust and authentication requirements.")
    print("Stage dependencies:")
    for step in CONFIG["steps"]:
        print(f"- {step['hook']}: skills={', '.join(step['skills'])}; agents={', '.join(step['agents'])}; MCP={', '.join(step['mcp'])}")
    if not manifest.exists():
        print("Dependency manifest is missing.")
        return
    data = json.loads(manifest.read_text(encoding="utf-8"))
    for item in data.get("components", []):
        if host and item.get("hosts") and host not in item["hosts"]:
            continue
        hosts = ", ".join(item.get("hosts", [])) or "all hosts"
        print(f"- {item.get('kind', 'component')} {item.get('id', '?')}: {item.get('status', 'unknown')} ({hosts})")
        if item.get("setup"):
            print(f"  Setup: {item['setup']}")
        if item.get("source"):
            print(f"  Source: {item['source']}")


def run_cli():
    parser = argparse.ArgumentParser(description="b-flow stage injector")
    parser.add_argument("--stage", choices=STEPS, help="stage hook to activate")
    parser.add_argument("--phase", help="phase label, e.g. phase-2")
    parser.add_argument("--status", action="store_true", help="print workflow status")
    parser.add_argument("--workspace", default=os.getcwd(), help="project root")
    parser.add_argument(
        "--frontend", action="store_true", help="activate the frontend add-ons for b-implement"
    )
    parser.add_argument("--handoff", action="store_true", help="print integration handoff")
    parser.add_argument("--host", choices=("codex", "opencode", "antigravity"), help="filter handoff by host")
    args = parser.parse_args()

    if args.handoff:
        handoff(args.host)
    elif args.status:
        print(build_status_message(load_state(args.workspace), args.workspace))
    elif args.stage:
        print(activate(args.stage, args.workspace, args.phase, args.frontend))
    else:
        parser.print_help()


def main():
    if len(sys.argv) > 1:
        run_cli()
    elif sys.stdin.isatty():
        print(build_status_message(load_state(os.getcwd()), os.getcwd()))
    else:
        run_hook()


if __name__ == "__main__":
    main()
