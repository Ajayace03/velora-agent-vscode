# Change Log

All notable changes to the "velora" extension will be documented in this file.

Check [Keep a Changelog](http://keepachangelog.com/) for recommendations on how to structure this file.

## [2.0.0] - Unreleased

Velora 2.0 is a rewrite: you review a plan before anything changes, every result is verified against your original project, and it works offline, with Gemini, a local model, GitHub Copilot, or from your editor's AI agent over MCP.

### Upgrading from 1.x

- **Python 3.11 or newer is now required** (1.x accepted 3.8). If Velora says it cannot find a suitable Python, install 3.11+ or point `velora.pythonPath` at it. Velora sets up a fresh private environment on the first run (about a minute).
- **Your settings move automatically.** `ai-project-refactorer.*` settings become `velora.*`, a Google API key saved in settings moves to the editor's secure storage, and the 1.x command IDs still work.
- **There is now a review step.** **Velora: Start Project Refactoring** shows the plan first; nothing changes until you click **Apply plan**.
- **Copy mode works as before** (`structured_project/`). Git-branch mode, verification, Undo, Update Docs and Sync are new.
- **No API key needed:** set **Velora: Provider** to `offline`, or use your editor's AI agent through MCP.

### Fixed
- The `editor` provider checks for models before a run. Cursor and Windsurf don't share their AI models with extensions: Velora now says so (instead of "sign in to GitHub Copilot"), points to using their Agent with Velora's MCP tools, and offers to switch to offline
- Velora never opens git's editor: with `core.editor` set to an editor such as `code --wait`, a git command that wanted one popped up that editor (VS Code, even when working in Cursor) and waited for it
- Cursor and Windsurf: **Set Up MCP Server** can add Velora to the editor's own MCP config (`~/.cursor/mcp.json`, `~/.codeium/windsurf/mcp_config.json`), keeping other servers and backing the file up, for editor versions that don't list extension-registered servers; whether Cursor accepted the registration is shown in the output panel
- Update Docs no longer lists pyproject.toml, CI, pre-commit, the smoke test and MIGRATION.md as "turned off": it says they are not part of Update Docs (a restructure creates them)
- Big generated Python files no longer stall a run: a 20 MB module took over 20 minutes and 3.4 GB of memory, now 2 seconds and under 100 MB. Modules over 1 MB are read from their imports and top-level definitions (they are still moved, rewritten and checked) and left out of the API reference; files with nothing to rewrite are not parsed; the docs check no longer slows down with the number of names
- Undoing an older run no longer deletes a newer run's output: only the newest run on a folder can be undone (two copy runs share `structured_project/`)
- Two Velora runs on the same project at once (two windows, an AI agent) no longer collide: each change takes a lock on the project and the second is refused with a clear message; the lock is released even if Velora is killed
- Files inside a nested git repository (vendored code, a submodule) are left where they are
- Notebook magics follow the move: `%run helpers.py` and `!python scripts/x.py data.csv` point at the new paths
- Update Docs leaves alone any Velora doc you edited (README, PROJECT_WORKFLOW.md, reference pages, data docs, ARCHITECTURE.md): each doc ends with an invisible fingerprint of its own text, and edited docs are listed as kept. A README you wrote after the restructure is never replaced
- An in-place sync can't be undone over changes you made afterwards: Undo names the changed files instead of losing them
- Git mode: a pre-commit hook that rejects Velora's commit is named and quoted in the error; a commit still waiting after 120 s (for example a signing passphrase prompt) is stopped and the run rolled back
- A damaged plan file and a failed phase now say what went wrong instead of a raw error or "see the output above"
- Symbolic links and Windows junctions are no longer followed out of the project: their files were planned, copied and, in git mode, moved out of the linked folder
- A case-only rename in an edited plan (`Utils.py` → `utils.py`) is applied and committed; it was silently ignored (and git on Windows/macOS kept the old name)
- Python files with a coding comment (`# -*- coding: latin-1 -*-`) are read, checked and rewritten in their declared encoding; they were left unchanged, so their imports broke silently
- `__import__("module")` follows the move like `importlib.import_module`; imports by a computed name and `sys.path` changes are listed in the result as things to check
- The CLI no longer crashes on a console that can't show its symbols (Windows cp1252, piped output)
- An empty project, or one whose files are all git-ignored, gets a clear message; a missing project folder is reported as bad input instead of "discovery failed, check your API key"
- Rewritten files keep their line endings and byte-order mark: on Windows, files with LF endings were written back with CRLF (and on Linux/macOS CRLF became LF), so git showed every rewritten file as completely changed; a UTF-8 BOM was dropped, and a file with one was rewritten even when nothing in it changed. Applies to the restructure, import repair and sync
- Module names inside strings follow the move: `mock.patch("module.name")`, `mock.patch.dict(...)`, `importlib.import_module(...)`, `reload` and `find_spec`. Tests that patch by name used to fail after a restructure; verification now also flags such strings when they stop resolving (found by the evaluation harness)
- Folders and modules are never named after Python keywords: a group of `import_*.py` modules became an `import/` package, which cannot be imported (now `import_/`, PEP 8 style); the plan validator also fixes such names in AI answers and edited plans (found by the evaluation harness)
- Entry-point smoke runs (`velora.runEntryPoints`) now run on a scratch copy like the other code-running checks, so files they write can no longer end up in the project or in Velora's git commit
- The project's own code (entry points, import smoke test, pytest) no longer sees the API keys Velora was given
- Import rewriting now works: relative imports were never rewritten because of a path bug, and absolute imports between project modules (`import utils`, `from helpers import x`) are now rewritten too, including renamed files
- The agent crashed on Python 3.8–3.11 (backslash inside an f-string in Phase 1)
- The AI's file plan is validated before anything moves: no writes outside the output folder, files the AI left out are kept, invented files are ignored, duplicate destinations are resolved
- `requirements.txt` generation: pipreqs is now found (it was looked up on PATH), and the pip-chill fallback, which listed the agent's own packages, is replaced by the project's original file
- Requirements cleanup no longer drops packages whose names contain "debug" or "testlib"
- An existing `requirements.txt` is never overwritten any more (it used to be replaced by a generated one, losing pinned versions); one is generated only when the project has none
- Requirements are detected locally instead of with pipreqs: imports from Python files and notebooks, mapped to distribution names (`sklearn` -> `scikit-learn`, `google.cloud.storage` -> `google-cloud-storage`), with exact versions from the project's own `.venv`/`venv`/`env` when there is one; test-only imports become development dependencies. Velora's own environment shrinks from 85 to 34 packages (no IPython or Jupyter)
- The success message is no longer shown when the agent fails
- Python not being installed now shows a clear message instead of an unhandled error
- Progress lines split across output chunks are parsed correctly

### Changed
- The Google API key is stored in VS Code's secure storage; the old setting is migrated automatically. New command: **Velora: Set Google API Key**
- Velora's intermediate files are kept in extension storage instead of the user's project, and venvs, caches, `node_modules` and earlier output are no longer scanned or copied
- Running the project's entry points during smoke tests is now opt-in (`runEntryPoints` setting)
- Velora only replaces a `structured_project` folder it created itself, and asks first
- Generated `__init__.py` files no longer use `from .module import *`
- An existing README is kept as `README.original.md`; Velora's own README is no longer moved there on a later run, and the README's file tree leaves out the docs Velora writes after drawing it, so re-running the docs gives the same README
- `PROJECT_WORKFLOW.md` written by someone else is kept instead of being overwritten
- Git remote URLs are stripped of embedded credentials and no longer sent to the AI; the code summary sent to the AI is capped in size
- The agent's Python environment lives in extension storage and packages are only reinstalled when requirements change
- Redesigned form: follows the VS Code theme, has a Content-Security-Policy, uses placeholders instead of prefilled answers and remembers your last answers
- Only one Velora panel and one run at a time; multi-root workspaces ask which folder to use
- Settings renamed to `velora.*` (`velora.model`, `velora.customModel`, `velora.pythonPath`, `velora.runEntryPoints`) and commands to `velora.start` / `velora.setApiKey`; 1.x settings are moved automatically and the old command IDs still work. `pythonPath` auto-detects Python when empty
- Default model is now `gemini-4-hydrogen` (Google reroutes `gemini-2.5-flash` from 1 December 2026); `velora.model` is a dropdown with descriptions
- AI requests use `thinking_level` instead of `temperature` (removed in newer Gemini models) and Gemini structured output with Pydantic schemas; rate limits and server errors are retried with backoff; clear messages for invalid keys, unknown models and quota limits
- Token usage is reported after every run; Phase 1 no longer calls the AI
- The extension talks to the Python core over JSON-RPC (one long-lived process) instead of command-line arguments
- Python dependencies are installed from a hash-pinned lockfile (`pip --require-hashes`)
- Extension requires a trusted workspace
- Minimum Python is now 3.11, the oldest version still receiving security updates (3.9 and 3.10 are end-of-life). The agent uses modern type hints and the built-in `tomllib`, so `pyproject.toml` dependencies (standard `[project]` and Poetry) are now read properly
- Repository split into `extension/` (TypeScript) and `core/` (the `velora-agent` Python package: CLI, JSON-RPC server, pipeline)
- Smaller package: compressed icon, no Python caches or dev files in the .vsix

### Added
- **Update Docs from the Code** (`velora docs`, RPC `updateDocs`, MCP `velora_update_docs`): rebuilds the README, `PROJECT_WORKFLOW.md`, API reference, data/notebook/model docs and package docstrings from the code as it is now, without moving files. Only files Velora wrote are refreshed (docs written by people are kept, and a user's README is kept as `README.original.md`); the docs check runs afterwards; every changed file is backed up and **Undo** restores them, leaving files edited since alone. A second update with no code changes writes nothing
- **Place New Files (Sync)** (`velora sync`, RPC `sync`, MCP `velora_sync`): in a project Velora already restructured, new files that are out of place move into the layout: tests, notebooks, data and models to the persona's folders, a loose module next to the modules it works with, a runnable script to `scripts/`/`experiments/`, a new package under `src/`. Files Velora placed before, and anything inside the existing packages and folders, never move. A dry run lists the placements (the extension shows them as a checklist); imports and data paths are rewritten, the result is verified and repaired like a restructure, and it is one commit on `velora/sync-<time>` in a clean git repository or in place with backups for **Undo**. A project Velora never restructured is left alone with a note
- **Status bar item**: shows what Velora is doing, then the last run's health score, verification and AI tokens; click to open the panel (`velora.statusBar` to hide it)
- **Getting-started walkthrough** (*Velora: Get Started*), shown once after install: choosing a provider, restructuring, review and verify, keeping the project current, and using Velora from AI agents
- `velora.defaultMode`: the apply mode the review panel selects first (`copy` or `git`)
- **Docs check** in verification ("Docs (commands, links, reference)"): every command Velora's docs give (`python file.py`, `python -m module`, `uvicorn module:app`, `flask --app`, `streamlit run`, console scripts) must run something that exists, every relative link must resolve, and the API reference must list every public name. Only Velora's own docs are checked, and problems are warnings. `velora eval` reports docs coverage (the share of the code's endpoints, commands, settings, run commands and public names that the docs mention) and how many runs had clean docs; offline on the corpus: 100% and 100%
- **Deep docs, fact-checked** (opt-in: `velora.docs.depth` = `deep`, `--deep-docs`): one more AI call writes `docs/ARCHITECTURE.md` (how the parts fit together, the folder diagram, a guide per folder, key-module summaries, where to start), the README's folder guide, summaries on the reference pages and the first line of package docstrings. The AI sees facts, never file contents, and every code-like name it writes (identifiers, modules, paths, endpoints, settings, commands) is checked against the code: a sentence that names something that doesn't exist is removed and reported. About 1-2.5k extra tokens; skipped offline
- **Data, notebook and model docs** (no AI): a data dictionary (`data/README.md`) with each file's size, row count, columns with inferred types and the share of empty values, which code reads and writes it, git-ignored data to download, and provenance to fill in; it never copies values out of the data. A notebook index (`notebooks/README.md`) with titles, the project modules and data each notebook uses, in numbered order; and a model card skeleton (`models/README.md`) with who writes and loads each model file
- **Project docs**: `CHANGELOG.md` (Keep a Changelog, with the restructure as the first entry), `CONTRIBUTING.md` with the real setup and check commands, and `CITATION.cff` for research projects (authors left for you to fill in). Existing files are kept; Velora refreshes only docs it wrote
- **A README shaped to the project**: built from the code, so every command and name is real. A quick start with the actual run command (`uvicorn shop.app:app --reload`, `flask --app app run`, the console script, or the first pipeline step), usage by kind of project (endpoints table, commands with their options, pipeline steps with what each reads and writes, scripts, an import example for libraries), a configuration table with defaults, a folder guide, development commands matching CI, links to the other docs, the license (or a note that there is none) and badges (CI for GitHub remotes, Python version, license). The AI writes only the description and features, from these same facts; offline, factual ones are used. The original README's description and usage are kept, quoted, instead of disappearing into `README.original.md`
- **API reference docs** (`docs/reference/`, no AI): every module, class and function with its signature, docstring and a link to the source line; web endpoints (FastAPI, Flask, Django) with full paths and the server start command; CLI commands (argparse, click, typer) with their options; and every environment variable with its default and where it is read. Velora refreshes its own pages on later runs and never touches a `docs/reference/` you wrote. `velora facts` prints what Velora finds in a project
- **Package docstrings**: each `__init__.py` Velora creates describes its package (modules and their main names, subpackages, who uses it) instead of a one-line placeholder
- **Evaluation harness** (`velora eval`): runs the corpus, plus a generated 700-file repository, against one or more models (`offline`, `gemini:<model>`, `openai:<model>@<url>`) and reports the runs with no new unresolved imports, projects whose tests still pass, generated-CI lint, AI plans used without fallback, token median / p95 and time, against the targets; it recommends the default model by success rate, then tokens. Offline today: 16/16 runs with no new unresolved imports, every test suite still passing, 0 tokens, and the 700-file repository restructured, verified and its tests run before and after in about 45 seconds (target: 2 minutes)
- The corpus grew from 6 to 15 projects (FastAPI service, research code, notebook-heavy analysis, a CLI with tests that patch by name, a project with existing errors, Streamlit, mixed packages, script-directory imports, an ML pipeline), described in `corpus/projects.toml`
- CI for the repository: core tests on Windows, macOS and Linux with Python 3.11-3.14, extension tests against the newest and the oldest supported VS Code on all three systems, the offline evaluation, and the packages. A release workflow publishes one build to the VS Code Marketplace, Open VSX, PyPI (trusted publishing) and GitHub Releases after approval; see `docs/RELEASE.md`
- `SECURITY.md`: what is sent to AI models, when your code runs, how secrets are kept, and how to report a vulnerability
- **MCP server for AI agents** (`velora mcp`, stdio): Cursor, VS Code's agent mode (Copilot), Claude Code, Windsurf and other MCP clients can restructure projects with Velora. Tools: `velora_analyze`, `velora_plan`, `velora_apply`, `velora_verify`, `velora_undo`, `velora_history`. **Host-agent mode costs Velora zero tokens**: Velora plans locally and hands the agent the same compact planning prompt its own AI call would use (groups of modules, never file contents); the agent's model answers it, and the answer goes through the same validation. The agent can also supply the README prose. Speaks the initialize-based protocol (2024-11-05 to 2025-11-25), which 2026-era clients reach through the `server/discover` fallback; checked against the official MCP Python SDK client
- **Velora: Set Up MCP Server for AI Agents**: installs Velora's environment and registers the server with the editor: through VS Code's MCP server definition provider API, through Cursor's `vscode.cursor.mcp.registerServer`, or, in editors with neither, by showing the `mcp.json` entry to add. Both APIs are detected at runtime, so older editors keep working
- **More AI providers** (`velora.provider`): `openaiCompatible` for any OpenAI-compatible server (OpenAI, Ollama, LM Studio, vLLM, OpenRouter; `velora.openaiCompatible.baseUrl` / `.model`, key via **Velora: Set OpenAI-Compatible API Key**), and `editor` for the editor's own models through VS Code's language model API (e.g. GitHub Copilot; `velora.editorModel`). The core asks the extension for editor-model answers over JSON-RPC; every answer is validated against the same schemas. CLI: `VELORA_PROVIDER=openaiCompatible` with `VELORA_OPENAI_BASE_URL`, `VELORA_MODEL` and `VELORA_OPENAI_API_KEY`
- **Generated project files** (templates, no AI; existing files are never overwritten, and each one is reported as created, kept or skipped): `pyproject.toml` (PEP 621: dependencies, console scripts for entry points with `main()`, src-layout packaging, ruff and pytest settings; replaces the old `setup.py`), an **import-linter layers contract** derived from the current imports between subpackages (only when they form no cycle), a **GitHub Actions CI** workflow, a **pre-commit** config, **`.env.example`** from the environment variables the code reads, **`AGENTS.md`** (layout, commands and conventions for contributors and AI assistants such as Cursor, Copilot and Claude Code), a smoke-test skeleton when the project has no tests, and **`MIGRATION.md`** (old path -> new path, new import names, new run commands, rewritten data paths, how to go back). The README links to them. Choose which with the `velora.generate` setting or `--no-generate KIND`
- Generated CI fails only on errors that break code (ruff `E9,F63,F7,F82`, import contracts, tests), so a restructured project passes its own CI from the first push; the wider ruff rule set stays advisory in the editor
- **Verification against your original project**: after applying a plan, Velora runs the same checks on the original and on the result and reports only the problems the restructure introduced; problems your project already had never count. Built in: every file compiles, project imports resolve (including scripts' sibling imports that worked before the move), and `from module import name` finds `name`. Also ruff (undefined names, now bundled) and pyright/basedpyright when installed (`velora.verify.typeChecker`). Opt-in, on a scratch copy so nothing they write reaches your project: import every module (`velora.verify.runImportSmokeTest`) and run pytest (`velora.verify.runTests`), with the project's `.venv`/`venv`/`env` interpreter or `velora.verify.projectPython`. In git-branch mode this all happens before the commit
- **Automatic import repair**: imports the restructure broke are fixed locally first: pointed at the module they imported in the original project, or at the one module that matches by name or defines the imported names. If an import still has several possible targets, one small AI call picks between the local candidates (never free text; answers outside the candidates are ignored); offline or over budget, they are listed for review. Repairs that don't reduce the problems are undone. Repaired files appear in Review Changes
- **Verification card** on the result screen: each check with its count before and after and how many problems are new, clickable new problems that open the file at the line, and the repairs made. **Velora: Verify the Last Run Again** (and `velora verify`, exit code 0 = no new problems, 5 = new problems) re-checks the result after you edit it
- **Review before anything changes**: Velora plans first and shows the plan in the panel, grouped by destination folder with the reason for each folder. Edit any destination, keep files where they are, filter the list, then apply. Edited plans are checked again before they are applied
- **Git-branch mode**: restructure in place on a new `velora/restructure-<time>` branch with one commit; git records the moves as renames, so file history follows them. Requires a clean working tree. Any failure rolls back completely
- **Undo** (`Velora: Undo Last Run`, panel button, `velora undo`): removes the copy-mode output folder, or switches back to the original branch and deletes Velora's branch (refused once the branch has been merged). Runs interrupted half-way can be undone too
- **Review Changes** (`Velora: Review Changes from the Last Run`): side-by-side diffs of every file Velora rewrote
- **More rewrites keep the code working**: `import pkg.module` without `as` (and every `pkg.module.x` use), data-file paths in code (`pd.read_csv("sales.csv")` -> `"data/raw/sales.csv"`), imports and paths inside Jupyter notebooks (relative to the notebook's new folder; magics preserved), and moved paths and `module:function` entry points in pyproject.toml, setup.cfg, Dockerfile, Makefile and CI workflows
- Command line: `velora plan`, `velora apply --plan-id … [--mode git] [--mapping-file …]`, `velora undo`, `velora history`, `velora verify`, `velora run --mode git`, with `--import-smoke`, `--run-tests`, `--type-checker`, `--project-python` and `--no-lint` on run/apply/verify; JSON-RPC `plan`, `apply` (with `verify` options), `undo`, `history`, `verify`
- **Token-minimal AI**: a run makes at most two small AI calls. Everything checkable is decided locally; the AI only chooses folders for groups of related modules (a compact prompt that lists groups, never file contents) and writes a few short, length-limited prose fields for the docs. The planning call is skipped entirely when the rules already decide everything. Measured on the same projects as before: about 1.3k tokens instead of 5.7k for 30 files, 4.1k instead of 25k for 160 files, 3.2k instead of 46k for 700 files
- **Token budget** (`velora.maxTokensPerRun`, default 10,000; `--max-tokens`): an AI step that would exceed it is skipped and its no-AI result is used; the run reports the estimate, the budget, the tokens used and any skipped steps
- **Pre-flight estimate**: `velora estimate` and the JSON-RPC `estimate` method compute a run's expected token use locally, without calling the AI; every run logs it before starting
- README.md and PROJECT_WORKFLOW.md are built from templates filled with facts (install and run commands, folder table, file tree, module list, a Mermaid diagram of folder dependencies), plus the AI's short prose when available
- **Offline mode** (`velora.provider: offline`, `velora run --offline`): restructures a project with no AI and no API key, using persona rules and import-graph grouping; documentation comes from templates
- Local project analysis: symbols, imports, entry points, the internal import graph, circular imports, unresolved imports, environment variables, data-file paths used in code, and framework detection (Django, Flask, FastAPI, Streamlit, data science)
- Persona layouts defined in TOML files; framework rules keep Django projects in place and move Flask `templates/`/`static/` with the app
- Related modules are grouped by name (routes, db, models, utils, …) and by who imports whom; small projects stay flat
- Project health score (0–100) before and after a run, with the reason for every deduction
- Warnings for data files the code opens by a path that the restructure changes
- `.gitignore` is respected: ignored files (often large data) are not copied, and the run reports how many were skipped
- Restructured projects use the standard **src layout**: code in `src/<package>/`, imported as `<package>.…` (not `src.…`), with a `pyproject.toml` for `pip install -e .`
- Sample-project corpus (`corpus/`) used to test the whole pipeline offline
- `velora` command-line tool (`velora run`, `velora rpc`, `velora version`) from the `velora-agent` Python package
- Tests: core pipeline, analysis, AI planner, budget, rewrites, plan/apply/undo on real git repositories, verification and repair (including the AI choice step, runtime checks and a missed rewrite repaired end to end in both modes), generated files and dependency detection, the MCP server (protocol, host-agent flow, official SDK client), Gemini, OpenAI-compatible and editor providers, core-to-extension requests, JSON-RPC server, CLI, the evaluation harness, the security fixes and the corpus in offline and AI mode, where every project verifies with no new problems in both modes and passes its own generated CI and builds a wheel (153, on Python 3.12, 3.13 and 3.14); extension activation, settings migration, plan validation, verification, generate and provider settings, MCP registration, editor-model requests from the real core, the bundled MCP server, and real-core plan/apply/verify/undo in copy and git mode (22), run against both the latest VS Code and the minimum supported version (1.85)

## [1.1.1] - 2026-11-22

### Fixed
- Switched the AI model from `gemini-2.5-flash` to `gemini-4-hydrogen`. From 1 December 2026 Google automatically routes `gemini-2.5-flash` requests to a smaller model (`gemini-3.5-flash-lite`).
- Removed the `temperature` setting from AI requests; newer Gemini models no longer accept it.
- The agent crashed on Python 3.8–3.11 before it started (a syntax error in Phase 1); it now runs on those versions again.

## [1.1.0] - 2026-03-09

### Changed
- Migrated from deprecated `google-generativeai` SDK to new `google-genai` SDK
- Updated AI model from `gemini-2.0-flash` / `gemini-1.5-flash` to `gemini-2.5-flash`
- Improved error handling — graceful API key validation before agent starts
- Fixed error popup spam from stderr (now shows only once)
- Fixed socket resource leak in internet connectivity check
- Removed stray JavaScript comment visible in the webview UI
- Updated README with comprehensive documentation

## [1.0.0]

- Initial release