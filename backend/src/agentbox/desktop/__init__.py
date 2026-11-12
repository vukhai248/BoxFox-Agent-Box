"""Desktop app control for agents (CUA plan C1, BoxFox-App docs/plans/2026-11-12-PLAN-CUA.md).

New code, outside the old runtime (`agent_core`): `provider.py` drives Vercel's agent-desktop
(accessibility tree first, real input only when needed), `bridge.py` is the tool surface CLI
agents get over BoxFox's MCP server.
"""
