# Hooking native (direct-API) agents to the BoxFox browser and to-dos

Written 2026-11-11 for the owner. CLI agents (Claude Code, Codex, OpenCode) already get these
tools through the turn's MCP bridge. Native agents get their tools from
`agent_core/tool_contracts.py`, which is the owner's work in progress, so it was not touched.
Everything below is ready to call; the changes are in `agent_core` only.

## What exists

| Module | Use |
|---|---|
| `agentbox/browser_bridge.py` | `TOOLS` (JSON schemas, MCP shape: `name`, `description`, `inputSchema`), `TOOL_NAMES`, `READ_ONLY`, `PROMPT_HINT`, `async call(sid, name, arguments, *, mode, workspace, notes_dir, turn)` → result dict, `{'error': ...}` for the model |
| `agentbox/browser_notes.py` | Site notes (used by `browser_site_notes`; nothing to wire separately) |
| `agentbox/todos.py` | `TOOLS`, `PROMPT_HINT`, `call(store, sid, name, arguments)` |

`browser_bridge.call` arguments:
- `mode`: the session's permission mode (`ask` / `auto` / `advance` / `full-machine`). Actions
  are refused in `ask`; `browser_run_code` needs `advance` or `full-machine`.
- `workspace`: the task's project folder (uploads may only use files inside it).
- `notes_dir`: the harness profile folder, `str(Path(runtime.store.path).parent)`.
- `turn`: one dict per turn (keeps the page address and which site notes were shown).

## Steps in `agent_core`

1. **Tool list** (`tool_contracts.py`): add `browser_bridge.TOOLS` and `todos.TOOLS` for host
   mode, converted to the contract's `tool(name, description, properties, required)` shape
   (`inputSchema.properties` / `inputSchema.required`). Put them in the `screenBrowser` group
   (`tool_groups.py`) next to `computer_use`.
2. **Dispatch** (runtime tool execution): for a name in `browser_bridge.TOOL_NAMES`,
   `await browser_bridge.call(sid, name, args, mode=..., workspace=..., notes_dir=..., turn=...)`;
   for `todo_write` / `todo_read`, `todos.call(runtime.store, sid, name, args)`. A result with
   `image` (a `data:image/png;base64,…` URL, from `browser_screenshot`) should become an image
   part for the model, like `computer_screen_capture`.
3. **Prompt**: append `browser_bridge.PROMPT_HINT` (when `browser_bridge.endpoint()` is not
   None, i.e. the desktop app offered its browser) and `todos.PROMPT_HINT`.
4. **Old `browser_use`**: drop it from host mode (it is only a deferred stub there,
   `sandbox/host_executor.DEFERRED_TOOLS`). Keep the Docker-sandbox `browser_use`
   (`sandbox/worker.py`) until the sandbox has a browser of its own: there is no desktop app
   inside the box. When that changes, remove `browser()` in `worker.py`, its executor entry
   and the contract.

## Checks after wiring

- `backend/tests/unit/test_browser_bridge.py` and `test_browser_phase6.py` show the call
  shapes with a fake desktop endpoint.
- In the app: a native-model task asked to "open example.com and click Learn more" should
  show the Browser tab, the agent bar, and steps named "Opened example.com", "Clicked on the page".
