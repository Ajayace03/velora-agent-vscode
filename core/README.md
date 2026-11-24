# velora-agent

The Python core of [Velora](../extension/README.md): it restructures a Python project, rewrites its imports, generates missing files and documentation, and verifies the result. The editor extension runs it over JSON-RPC; it also works on its own from a terminal.

## Install

```bash
pip install velora-agent        # Python 3.11+
```

## Usage

```bash
export GOOGLE_API_KEY=...            # PowerShell: $env:GOOGLE_API_KEY = "..."
velora run --project-path path/to/project --persona Developer \
           --pain-points "messy imports,no docs" --use-cases "src layout,docs"
velora run --project-path path/to/project --persona Student --offline   # no AI, no key
velora estimate --project-path path/to/project --persona Developer      # expected AI tokens
velora plan --project-path path/to/project --persona Developer --offline # plan only (prints planId)
velora apply --project-path path/to/project --plan-id <planId> --mode git # apply on a new branch
velora docs --project-path path/to/project --offline                   # update Velora's docs from the code
velora sync --project-path path/to/project --dry-run                   # where new files would go (drop --dry-run to move them)
velora undo --project-path path/to/project                              # undo the last run (restructure, sync or docs)
velora verify --project-path path/to/project --run-tests                # check the last run again (0 = no new problems)
velora history --project-path path/to/project
velora rpc                           # JSON-RPC over stdio (used by the extension)
velora mcp                           # MCP server over stdio, for AI agents (zero Velora tokens)
velora eval --corpus ../corpus --model offline --model gemini:gemini-4-hydrogen   # compare models
velora version
```

Providers: Gemini by default (`GOOGLE_API_KEY`); any OpenAI-compatible server with `VELORA_PROVIDER=openaiCompatible`, `VELORA_OPENAI_BASE_URL`, `VELORA_MODEL` (and `VELORA_OPENAI_API_KEY` if needed); or `--offline`.

The restructured project is written to `<project>/structured_project`; the original files are not changed.

Every apply is verified against the original project: only problems the restructure introduced count, and broken imports are repaired automatically. `--import-smoke` and `--run-tests` add checks that run the project's code (on a scratch copy, with the project's `.venv`/`venv`/`env` Python or `--project-python`); `--type-checker off` skips pyright/basedpyright.

Later, as the code changes: `velora docs` rebuilds the README, API reference and data/notebook/model docs from the code without moving anything (only files Velora wrote are refreshed; every change is backed up for `velora undo`), and `velora sync` moves new files that are out of place (loose modules, tests, notebooks, data) into the existing layout, rewriting imports and verifying the result: a commit on a new branch in a clean git repository (`--mode auto`, the default), otherwise in place with backups.

It also generates `pyproject.toml`, a CI workflow, a pre-commit config, `.env.example`, `AGENTS.md`, `MIGRATION.md` and a smoke test from templates (never overwriting existing files); `--no-generate KIND` turns one off (`pyproject`, `importContract`, `ci`, `preCommit`, `envExample`, `agentsMd`, `testSkeleton`, `migration`).

## Development

```bash
cd core
uv venv && uv pip install -r requirements.lock      # exact, hash-pinned dependencies
PYTHONPATH=src python -m unittest discover -s tests -v
```

Regenerate the lockfile after changing dependencies in `pyproject.toml`:

```bash
uv pip compile pyproject.toml --universal --python-version 3.11 --generate-hashes -o requirements.lock
```

## Layout

| Module | Role |
|---|---|
| `cli.py` | `velora` command |
| `rpc.py` | JSON-RPC 2.0 server over stdio |
| `pipeline.py` | The workflow: create_plan, apply_plan (copy or git branch), undo_run, run history |
| `rewrite.py` | Rewrites imports, data-file paths, notebooks and config files after the move |
| `gitops.py` | Git helpers for git-branch mode, limited to the project folder |
| `verify/` | Checks run on the original (baseline) and the result: built-in syntax/imports/names, ruff, pyright, opt-in import smoke test and pytest; only new findings count |
| `repair.py` | Fixes imports the restructure broke: local lookups first, then one AI call choosing between candidates |
| `generate/` | Project files from templates (pyproject, CI, pre-commit, .env.example, AGENTS.md, MIGRATION.md, smoke test) and local dependency detection |
| `docs_update.py` | `velora docs`: rebuilds Velora's docs from the code without moving files; backups for undo |
| `sync.py` | `velora sync`: places new files in an already-restructured project, verified, undoable |
| `evaluation.py` | `velora eval`: runs the corpus (and a generated 700-file repository) per model; success rates, tokens, time; recommends the default |
| `mcp_server.py` | MCP server: velora_analyze / plan / apply / verify / sync / update_docs / undo / history |
| `host.py` | Host-agent mode: the calling agent answers the planning prompt instead of a model |
| `verification.py` | Baseline, verify, repair and report, used by `apply_plan` and `velora verify` |
| `discovery.py` / `restructure.py` / `documentation.py` | Phases 1–3 |
| `scan.py` | Finds files (respecting `.gitignore`) and classifies each by kind |
| `analysis.py` | Per-module facts, import graph, cycles, unresolved imports, frameworks — all local |
| `rules.py` + `personas/*.toml` | Persona and framework placement rules |
| `grouping.py` | Groups loose modules by name and by import relationships |
| `planner.py` | The offline planner (no AI) and data-path warnings |
| `ai_planner.py` | The token-minimal AI planner: one compact call deciding folders for groups |
| `docs_writer.py` | README / workflow templates plus one short prose call |
| `estimate.py` | Pre-flight token estimate (no AI calls) |
| `health.py` | Project health score (0–100) with explained deductions |
| `llm.py` | The only way the pipeline calls an AI model; tracks token usage |
| `providers/` | Model providers: Gemini, OpenAI-compatible, and the editor's models (asked through the extension) |
| `common.py` | Shared constants, file helpers and module naming (src layout) |

Tests run the whole pipeline offline on the sample projects in [`../corpus`](../corpus).
