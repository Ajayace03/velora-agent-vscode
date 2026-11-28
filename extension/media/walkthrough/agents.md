# Use Velora from AI agents

Velora is also an MCP server. In VS Code it is registered automatically for Copilot agent
mode. For Cursor, Windsurf, Claude Code and other clients, **Velora: Set Up MCP Server for
AI Agents** shows the configuration to copy.

The agent's own model makes the folder and wording choices, so Velora uses no tokens.
The tools are `velora_analyze`, `velora_plan`, `velora_apply`, `velora_verify`,
`velora_sync`, `velora_update_docs`, `velora_undo` and `velora_history`.

Try asking your agent: *"Use Velora to restructure this project on a git branch, then verify it."*
