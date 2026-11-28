# velora-agent

**Restructure a messy Python project into a clean, documented one, with proof that nothing broke.**

`velora-agent` is the engine behind the [Velora editor extension](https://marketplace.visualstudio.com/items?itemName=cryptarchs.velora) for VS Code, Cursor, Windsurf and VSCodium. On its own it gives you two things:
- the `velora` command for terminals and CI
- an MCP server for AI agents

It plans a better layout, moves the files, rewrites every import, generates the project files and documentation, and then checks the result against your original code. It works offline with no API key, or with Google Gemini, a local model (Ollama, LM Studio) or OpenAI.

- **Requires:** Python 3.11 or newer
- **License:** MIT
- **Source and issues:** [github.com/Ajayace03/velora-agent-vscode](https://github.com/Ajayace03/velora-agent-vscode)

---

## Features

- **A plan you can review.** `velora plan` shows every move and the reason for each folder before anything changes.
- **Two safe ways to apply:**
  - **Copy mode** writes the result to a new `structured_project/` folder; your project is not touched.
  - **Git mode** restructures in place on a new branch, as one commit, and keeps file history as renames.
- **Imports that keep working.** Velora rewrites:
  - absolute, relative and dotted imports
  - `mock.patch("…")` and `importlib` strings
  - data-file paths in code and notebooks
  - notebook `%run` paths
  - entry points in config files

  Encodings and line endings are kept.
- **Proof that nothing broke.** Velora checks the original project and the result the same way and reports only problems the restructure **introduced**. Broken imports are repaired automatically.
- **Project files and docs from your code:**
  - **Project files:** `pyproject.toml`, a GitHub Actions workflow, a pre-commit config, `.env.example`, `AGENTS.md`, `MIGRATION.md` and a smoke test.
  - **Docs:** a README, an API reference, and data, notebook and model docs.

  Existing files are never overwritten.
- **Keeps up as the code changes.** `velora docs` rebuilds the docs, and `velora sync` places new files into the layout.
- **Undo anything.** Every run can be undone with `velora undo`.

---

## Install

```bash
pip install velora-agent
```

or run it without installing, with [uv](https://docs.astral.sh/uv/):

```bash
uvx --from velora-agent velora --help
```

---

## Quick start

```bash
# Plan and apply in one go, with no AI and no key (writes ./structured_project)
velora run --project-path . --persona Developer --offline

# The same, in place on a new git branch (needs a clean working tree)
velora run --project-path . --persona Developer --offline --mode git

# Check the result again later; exit code 0 means no new problems
velora verify --project-path .

# Undo the last run
velora undo --project-path .
```

Personas choose the layout:
- `Developer`: a `src/` package with sub-packages
- `Data Scientist`: `data/`, `notebooks/`, `scripts/`, `models/`
- `Researcher`: `experiments/`, `results/`
- `Student`: a flat `src/`

---

## Commands

| Command | What it does |
|---|---|
| `velora run` | Plan and apply in one go (`--mode copy` or `--mode git`) |
| `velora plan` | Plan only; prints the plan and its `planId`. Nothing changes. |
| `velora apply` | Apply a saved plan (`--plan-id`), optionally with an edited mapping (`--mapping-file`) |
| `velora verify` | Check the last run's result again (exit code 5 when there are new problems) |
| `velora undo` | Undo the last restructure, sync or docs update (or `--run-id`) |
| `velora docs` | Rebuild Velora's docs from the code as it is now; nothing moves |
| `velora sync` | Place new files in a project Velora already restructured (`--dry-run` to preview) |
| `velora history` | List runs |
| `velora estimate` | Estimate a run's AI token use (no AI calls) |
| `velora facts` | Print what Velora finds in a project: endpoints, CLI commands, settings, public API |
| `velora mcp` | Run the MCP server for AI agents |
| `velora rpc` | JSON-RPC over stdio (used by the editor extension) |
| `velora version` | Print the version |

Run `velora <command> --help` for every option.

**Useful options:**
- `--persona`
- `--offline`
- `--max-tokens` (default 10,000; 0 = no limit)
- `--no-generate KIND` (repeatable): `pyproject`, `importContract`, `ci`, `preCommit`, `envExample`, `agentsMd`, `testSkeleton`, `migration`, `reference`, `packageDocstrings`, `dataDocs`, `projectDocs`
- `--deep-docs` (an AI-written `docs/ARCHITECTURE.md`, fact-checked against the code)

**Exit codes:**

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | Bad input |
| 2 | Discovery failed |
| 3 | Planning or restructuring failed |
| 4 | Docs failed |
| 5 | Verification found new problems |

---

## AI providers

Without `--offline`, Velora uses an AI model only to name folders and write short prose; everything else is local. Configure it with environment variables:

| Provider | Environment |
|---|---|
| Google Gemini (default) | `GOOGLE_API_KEY` (free from [Google AI Studio](https://aistudio.google.com/apikey)); optional `VELORA_MODEL` (default `gemini-4-hydrogen`) |
| OpenAI-compatible (Ollama, LM Studio, OpenAI, …) | `VELORA_PROVIDER=openaiCompatible`, `VELORA_OPENAI_BASE_URL` (e.g. `http://localhost:11434/v1`), `VELORA_MODEL`, and `VELORA_OPENAI_API_KEY` if the server needs one |
| None | `--offline` |

A run typically uses 2,000–5,000 tokens, within the `--max-tokens` budget.

---

## Use with AI agents (MCP)

`velora mcp` is a local MCP server (stdio). The calling agent's own model makes the folder and wording choices, so Velora itself uses no tokens and needs no API key. Add it to your client's MCP configuration:

```json
{
  "mcpServers": {
    "velora": {
      "command": "uvx",
      "args": ["--from", "velora-agent", "velora", "mcp"]
    }
  }
}
```

**Tools:**

| Tool | What it does |
|---|---|
| `velora_analyze` | Analyse and plan (changes nothing) |
| `velora_plan` | Build a plan from the agent's own folder choices |
| `velora_apply` | Apply a plan |
| `velora_verify` | Check a run again |
| `velora_sync` | Place new files |
| `velora_update_docs` | Rebuild the docs |
| `velora_undo` | Undo a run |
| `velora_history` | List runs |

---

## Verification

| Check | Runs your code? |
|---|---|
| Syntax, project imports, imported names | No |
| Docs: commands, links and API reference entries | No |
| ruff: undefined names | No |
| pyright / basedpyright, when installed (`--type-checker off` to skip) | No |
| Import every module (`--import-smoke`) | Yes, on a scratch copy |
| pytest (`--run-tests`) | Yes, on a scratch copy |

Checks that run your code use your project's `.venv`, `venv` or `env` Python (or `--project-python`). Velora's API keys are removed from their environment first.

---

## Privacy

- **File contents are never sent to an AI model.** With an AI provider, Velora sends only module and folder names, a few symbol names, the first line of each docstring, and your stated goals (capped in length).
- **No data leaves your machine** offline or with the MCP server.
- **No telemetry:** Velora collects no usage data.

The full policy is in [SECURITY.md](https://github.com/Ajayace03/velora-agent-vscode/blob/main/SECURITY.md).

---

## Development

```bash
git clone https://github.com/Ajayace03/velora-agent-vscode
cd velora-agent-vscode/core
uv venv && uv pip install --require-hashes -r requirements.lock
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests      # Windows: .venv\Scripts\python
```

The tests run the whole pipeline offline on the sample projects in [`corpus/`](https://github.com/Ajayace03/velora-agent-vscode/tree/main/corpus). See the [repository README](https://github.com/Ajayace03/velora-agent-vscode#readme) for the extension and the release process.

---

## Links

- **Changelog:** [extension/CHANGELOG.md](https://github.com/Ajayace03/velora-agent-vscode/blob/main/extension/CHANGELOG.md)
- **Editor extension:** [VS Code Marketplace](https://marketplace.visualstudio.com/items?itemName=cryptarchs.velora) and [Open VSX](https://open-vsx.org/extension/cryptarchs/velora)
- **Issues:** [GitHub Issues](https://github.com/Ajayace03/velora-agent-vscode/issues)

## Owner

Built and maintained by **Ajay Bharathi A** ([@Ajayace03](https://github.com/Ajayace03)).

## License

[MIT](https://github.com/Ajayace03/velora-agent-vscode/blob/main/LICENSE)
