# Velora for VS Code

![Velora](images/banner_velora.png)

**Turn a messy Python project into a clean, documented one, with proof that nothing broke.**

Velora plans a better folder structure for your project, shows you the plan, moves the files, rewrites every import, generates the project files and documentation, and then checks the result against your original code. You review everything before it changes, and every run can be undone.

[![VS Code Marketplace](https://img.shields.io/badge/VS%20Code-Marketplace-0078d4?logo=visualstudiocode)](https://marketplace.visualstudio.com/items?itemName=cryptarchs.velora)
[![Open VSX](https://img.shields.io/badge/Open%20VSX-Cursor%20%C2%B7%20Windsurf%20%C2%B7%20VSCodium-a60ee5)](https://open-vsx.org/extension/cryptarchs/velora)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776ab?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/Ajayace03/velora-agent-vscode/blob/HEAD/LICENSE)

Works in **VS Code**, **Cursor**, **Windsurf**, **Antigravity** and **VSCodium**, on Windows, macOS and Linux. Use it **offline with no API key**, with **Google Gemini**, a local model through **Ollama**, **GitHub Copilot**, or from your editor's **AI agent** over MCP.

---

## Contents

- [Features](#features)
- [Quick start](#quick-start)
- [Requirements](#requirements)
- [Choose how Velora thinks](#choose-how-velora-thinks)
- [Using Velora](#using-velora)
- [Verification and repair](#verification-and-repair)
- [What Velora generates](#what-velora-generates)
- [Keeping the project current](#keeping-the-project-current)
- [Use Velora from an AI agent (MCP)](#use-velora-from-an-ai-agent-mcp)
- [Layouts by persona](#layouts-by-persona)
- [Commands](#commands)
- [Settings](#settings)
- [Command line](#command-line)
- [Privacy and security](#privacy-and-security)
- [Troubleshooting](#troubleshooting)
- [Known limitations](#known-limitations)
- [Release notes](#release-notes)
- [Owner](#owner)
- [License](#license)

---

## Features

**Review before anything changes.** Velora shows the full plan first: every file, where it goes and why. Change any destination or keep a file where it is, then apply.

**Two safe ways to apply.**
- **Copy mode** writes the result to a new `structured_project/` folder. Your project is not touched.
- **Git-branch mode** restructures in place on a new branch, as one commit. Git records the moves as renames, so file history is kept.

**Imports that keep working.** Velora rewrites absolute, relative and dotted imports, `mock.patch("…")` and `importlib` strings, data-file paths in code and notebooks, notebook `%run` paths, and entry points in config files. Your files keep their encoding and line endings.

**Proof that nothing broke.** After every run, Velora checks your original project and the result the same way and reports only problems the restructure **introduced**. Broken imports are repaired automatically.

**Project files and documentation from your code.**
- **Project files:** `pyproject.toml`, a GitHub Actions CI workflow, a pre-commit config, `.env.example`, `AGENTS.md`, `MIGRATION.md` and a smoke test.
- **Docs:** a README, an API reference, and data, notebook and model docs.

Everything is built from facts found in your code, and your existing files are never overwritten.

**Keeps up as the code changes.** Rebuild the docs from the code at any time, and let Velora place new files into the layout with their imports rewritten.

**Health score.** See your project's structure score before and after (0–100), with the reason for every point lost.

**Undo anything.** Every restructure, sync and docs update can be undone with one command.

**Low token use.** With an AI provider, a run uses a few small calls (typically 2,000–5,000 tokens) within a budget you set, and your file contents are never sent. Offline mode uses no AI at all.

---

## Quick start

1. **Install Velora** from the Extensions view (`Ctrl+Shift+X` / `Cmd+Shift+X`): search for **Velora**. In Cursor, Windsurf and VSCodium it comes from Open VSX.
2. **Open your Python project folder** (File → Open Folder) and trust the workspace when asked.
3. Run **Velora: Start Project Refactoring** from the Command Palette (`Ctrl+Shift+P` / `Cmd+Shift+P`).
4. Choose your role (Developer, Data Scientist, Researcher or Student), describe what bothers you about the project, and click **Plan the restructure**.
5. **Review the plan**, choose **Copy** or **Git branch**, and click **Apply plan**.

On the first run, Velora sets up its own Python environment (about a minute, internet needed once); later runs reuse it. No API key is needed if you set **Velora: Provider** to `offline`.

New to Velora? Run **Velora: Get Started** for a short walkthrough.

---

## Requirements

| | |
|---|---|
| **Editor** | VS Code 1.85 or newer, or a VS Code-based editor (Cursor, Windsurf, Antigravity, VSCodium) |
| **Python** | 3.11 or newer, installed on your computer. Velora creates a private virtual environment for itself; your project's own environment is not changed. |
| **Git** | Only for git-branch mode |
| **AI provider** | Optional. See [Choose how Velora thinks](#choose-how-velora-thinks). |

The workspace must be trusted, because Velora reads and copies your project's files.

---

## Choose how Velora thinks

Set **Velora: Provider** (`velora.provider`). Every provider plans the same way: the AI only names folders and writes short prose, while moving files, rewriting imports, generating files and verifying always happen locally.

| Provider | What you need | Notes |
|---|---|---|
| `offline` | Nothing | Persona rules and an analysis of how your modules import each other decide the layout; docs come from templates. Free, private, works without internet. |
| `gemini` (default) | A free key from [Google AI Studio](https://aistudio.google.com/apikey), saved with **Velora: Set Google API Key** | Default model: `gemini-4-hydrogen` (change it with `velora.model`) |
| `openaiCompatible` | A server URL and model, such as Ollama (`http://localhost:11434/v1`), LM Studio or OpenAI | Key is optional (not needed for local servers): **Velora: Set OpenAI-Compatible API Key** |
| `editor` | VS Code with GitHub Copilot (or another model provider) signed in | Uses the editor's own models. Cursor and Windsurf don't share their models with extensions; use their Agent with MCP instead. |

API keys are kept in your editor's secure storage, never in settings files.

**Using Velora from an AI agent instead?** The agent's own model does the thinking, so Velora uses no tokens and needs no key. See [Use Velora from an AI agent](#use-velora-from-an-ai-agent-mcp).

---

## Using Velora

### 1. Plan

Run **Velora: Start Project Refactoring**. Choose your role, and describe your pain points, goals and what success looks like. Click **Plan the restructure** (or press `Ctrl+Enter` / `Cmd+Enter`).

Velora analyses the project locally and shows the plan. **Nothing changes yet.**

### 2. Review

Every move is listed by destination folder, with the reason for each folder. You can:

- change any destination,
- tick **keep in place** for files that should not move,
- see data files whose paths in your code will be updated.

Files ignored by your `.gitignore` (often large data folders) are left out and counted.

### 3. Apply

Choose where the result goes:

- **Copy to `structured_project/`**: a fresh copy; your project stays as it was.
- **Restructure in place on a new git branch**: available in a git repository with no uncommitted changes. Velora creates `velora/restructure-<time>`, moves the files and commits once.

Set `velora.defaultMode` to choose which option is selected first.

### 4. Check the result

The result screen shows:
- the verification for each check,
- the health score before and after,
- every generated file.

**Review changes** opens side-by-side diffs of each rewritten file. Click a problem to open the file at that line. **Undo** removes the copy, or switches back to your branch and deletes Velora's.

The status bar shows what Velora is doing and the last run's result; click it to open the panel. Detailed logs are in the **Velora AI Agent** output panel. Cancel a run from its progress notification.

### Running the restructured project

Velora uses the standard Python **src layout**: your code lives in `src/<package>/`. Install the project once, then run entry points as modules:

```bash
pip install -e .              # once; makes the packages in src/ importable
python -m my_project.main     # instead of: python main.py
```

The generated `README.md` lists the exact commands for your project.

---

## Verification and repair

Velora runs the same checks on your original project and on the result, and reports only problems the restructure **introduced**. Problems your project already had never count against it.

| Check | What it finds | Runs your code? |
|---|---|---|
| Syntax | Files that no longer compile | No |
| Project imports | Imports of your own modules that resolve nowhere | No |
| Imported names | `from module import name` where `module` has no `name` | No |
| Docs | Commands, links and reference entries in Velora's docs that point at nothing | No |
| ruff | Undefined names, such as `pkg.mod.x` left behind | No |
| pyright / basedpyright | Missing imports and unknown symbols (when installed) | No |
| Import every module | Modules that fail to import only after the move (`velora.verify.runImportSmokeTest`) | Yes, on a scratch copy |
| pytest | Tests that fail only after the move (`velora.verify.runTests`) | Yes, on a scratch copy |

When an import breaks, Velora **repairs** it before finishing. It points the import at the module it used in your original project, or at the one module that matches. If several modules fit, one small AI call chooses between them; offline, they are listed for you. In git-branch mode, verification and repairs happen before the commit.

After editing the result yourself, run **Velora: Verify the Last Run Again**.

---

## What Velora generates

Generated files are built from templates filled with facts found in your code. **Existing files are never overwritten**, and each kind can be turned off with `velora.generate`.

| File | Contents |
|---|---|
| `pyproject.toml` | PEP 621 metadata, dependencies, ruff and pytest settings, and an import-linter contract when your packages are layered |
| `.github/workflows/ci.yml` | Lint, import contracts and tests on every push |
| `.pre-commit-config.yaml` | ruff hooks |
| `.env.example` | The environment variables your code reads |
| `tests/test_smoke.py` | Import tests, when the project has no tests |
| `requirements.txt` | From your imports, with exact versions from your `.venv` when it has one (only when the project has none) |
| `MIGRATION.md` | Where every file went, and the new import names |
| `AGENTS.md` | Layout, commands and conventions for contributors and AI assistants |
| `README.md` | What the project does, how to install and run it, its endpoints, commands and settings. An existing README is kept as `README.original.md`. |
| `docs/reference/` | API reference: every module, class and function, plus endpoints, CLI commands and configuration |
| `data/README.md`, `notebooks/README.md`, `models/README.md` | A data dictionary (columns and types, never the values), a notebook index and a model card |
| `CHANGELOG.md`, `CONTRIBUTING.md`, `CITATION.cff` | Project docs, depending on the kind of project |
| `docs/ARCHITECTURE.md` | Optional (`velora.docs.depth` = `deep`): how the parts fit together. Every name in it is checked against your code. |

---

## Keeping the project current

After the restructure, keep working as usual. When the code has changed:

- **Velora: Update Docs from the Code** rebuilds the README, the API reference and the data, notebook and model docs. Nothing moves. Docs you wrote, and Velora docs you edited, are kept; the result lists them.
- **Velora: Place New Files (Sync)** finds new files that are out of place (a module at the root, a test next to the code, a notebook, a data file) and shows where each would go. Untick any that should stay, press Enter, and Velora moves them, rewrites the imports and verifies the result. Files already in the layout never move.

Both can be undone. In a clean git repository, a sync is one commit on `velora/sync-<time>`; otherwise the files are backed up for **Undo**.

---

## Use Velora from an AI agent (MCP)

Velora is also an MCP server, so the agent in your editor can restructure a project for you: Copilot agent mode, Cursor, Windsurf, Claude Code and others. The agent's own model does the thinking, so **Velora uses no tokens and needs no API key**.

1. Run **Velora: Set Up MCP Server for AI Agents** once.
   - **VS Code** registers it automatically.
   - **Cursor and Windsurf:** click **Add to MCP config** if the agent doesn't list `velora`.
   - **Other clients:** copy the configuration Velora shows.
2. Ask your agent, for example: *"Restructure this project with Velora using the Data Scientist layout on a git branch, then show me the verification."*

| Tool | What it does |
|---|---|
| `velora_analyze` | Analyses the project and plans a layout (changes nothing) |
| `velora_plan` | Builds a plan from the agent's own folder choices |
| `velora_apply` | Applies a plan, generates the files and verifies the result |
| `velora_verify` | Checks a run again |
| `velora_sync` | Places new files in the layout |
| `velora_update_docs` | Rebuilds the docs from the code |
| `velora_undo` | Undoes a run |
| `velora_history` | Lists runs |

From a terminal: `velora mcp`, or `uvx --from velora-agent velora mcp`.

---

## Layouts by persona

| Persona | Layout |
|---|---|
| **Developer** | `src/<package>/` with sub-packages for related modules, `tests/`, `docs/` |
| **Data Scientist** | `src/<package>/` for reusable code, `scripts/`, `notebooks/`, `data/raw/`, `models/`, `reports/figures/` |
| **Researcher** | `src/<package>/` for shared code, `experiments/`, `notebooks/`, `data/raw/`, `results/` |
| **Student** | A flat `src/`, `tests/`, `data/`, `docs/`; no deep nesting |

Velora also follows framework conventions: Django apps stay in place, and Flask templates and static files move with the app.

---

## Commands

| Command | What it does |
|---|---|
| **Velora: Start Project Refactoring** | Opens the panel: plan, review, apply |
| **Velora: Review Changes from the Last Run** | Side-by-side diffs of every rewritten file |
| **Velora: Verify the Last Run Again** | Re-checks the result, for example after you edited it |
| **Velora: Undo Last Run** | Undoes the last restructure, sync or docs update |
| **Velora: Update Docs from the Code** | Rebuilds Velora's docs; nothing moves |
| **Velora: Place New Files (Sync)** | Moves new files into the layout |
| **Velora: Set Up MCP Server for AI Agents** | Makes Velora available to your editor's agent |
| **Velora: Set Google API Key** | Saves your Gemini key in secure storage |
| **Velora: Set OpenAI-Compatible API Key** | Saves a key for OpenAI or another compatible server |
| **Velora: Get Started** | Opens the walkthrough |

---

## Settings

Search for **Velora** in Settings (`Ctrl+,` / `Cmd+,`).

| Setting | Description | Default |
|---|---|---|
| `velora.provider` | `offline`, `gemini`, `openaiCompatible` or `editor` | `gemini` |
| `velora.model` | The Gemini model | `gemini-4-hydrogen` |
| `velora.customModel` | Any other Gemini model ID; overrides `velora.model` | *(empty)* |
| `velora.openaiCompatible.baseUrl` | Server URL for `openaiCompatible`, e.g. `http://localhost:11434/v1` | *(empty)* |
| `velora.openaiCompatible.model` | Model name for `openaiCompatible` | *(empty)* |
| `velora.editorModel` | Editor model family or ID for `editor`; empty uses the first one offered | *(empty)* |
| `velora.maxTokensPerRun` | Most AI tokens a run may use; a step that would exceed it uses its no-AI result. `0` = no limit. | `10000` |
| `velora.docs.depth` | `standard`, or `deep` for `docs/ARCHITECTURE.md`, folder guides and module summaries (one more AI call) | `standard` |
| `velora.generate` | Which files to generate: `pyproject`, `importContract`, `ci`, `preCommit`, `envExample`, `agentsMd`, `testSkeleton`, `migration`, `reference`, `packageDocstrings`, `dataDocs`, `projectDocs` | all on |
| `velora.defaultMode` | The apply mode selected first: `copy` or `git` | `copy` |
| `velora.verify.typeChecker` | `auto` uses pyright/basedpyright when installed; `off` skips it | `auto` |
| `velora.verify.runImportSmokeTest` | Import every module before and after. **Runs your modules' top-level code** (on a scratch copy). | `false` |
| `velora.verify.runTests` | Run pytest before and after. **Runs your tests** (on a scratch copy). | `false` |
| `velora.verify.projectPython` | Python with your project's dependencies, for the two checks above; empty uses your `.venv`/`venv`/`env` | *(empty)* |
| `velora.runEntryPoints` | Run the result's entry points as a smoke test. **Runs your code** (on a scratch copy). | `false` |
| `velora.pythonPath` | Python 3.11+ used to create Velora's environment; empty detects it | *(empty)* |
| `velora.statusBar` | Show Velora in the status bar | `true` |

Settings from Velora 1.x (`ai-project-refactorer.*`) are moved to these names automatically.

---

## Command line

Velora's engine is also a command-line tool, for terminals and CI:

```bash
pip install velora-agent
velora run --project-path . --persona Developer --offline          # plan and apply (copy mode)
velora run --project-path . --persona Developer --offline --mode git
velora docs --project-path . --offline                             # update the docs
velora sync --project-path . --dry-run                             # where new files would go
velora verify --project-path .                                     # exit code 0 = no new problems
velora undo --project-path .
```

Run `velora --help` for every command and option.

---

## Privacy and security

- **Your file contents are never sent to an AI model.** With an AI provider, Velora sends only:
  - module and folder names,
  - a few symbol names,
  - the first line of each docstring,
  - your stated goals (capped in length).

  Offline mode and the MCP server send nothing.
- **Your code only runs if you ask.** Velora reads your code without running it. The three opt-in checks above run on a scratch copy, with Velora's API keys removed from the environment.
- **Keys stay in secure storage** and are never written to settings, logs or your project.
- **Dependencies are hash-pinned:** Velora installs its own dependencies from a lockfile into a private environment.
- **No telemetry:** Velora collects no usage data.

The full policy, and how to report a vulnerability privately, is in [SECURITY.md](https://github.com/Ajayace03/velora-agent-vscode/blob/HEAD/SECURITY.md).

---

## Troubleshooting

**"Velora needs a Google Gemini API key"**
Run **Velora: Set Google API Key**, or set **Velora: Provider** to `offline` to work without AI.

**"No Python installation was found" or environment errors**
Install Python 3.11 or newer and check `python --version` (`py -3 --version` on Windows). If Python is in an unusual place, set `velora.pythonPath`. On Debian or Ubuntu, also install `python3-venv`.

**"This editor doesn't share its AI models with extensions"**
Cursor and Windsurf keep their models for their own Agent. Use Velora from their Agent over MCP, or choose another provider.

**"Verification found new problems"**
Each problem is listed on the result screen; click one to open the file. Fix it (or undo the run), then run **Velora: Verify the Last Run Again**. The import and test checks use your project's Python (`.venv`, `venv`, `env` or `velora.verify.projectPython`).

**"Git-branch mode is not available"**
The project must be a git repository with a current branch and no uncommitted, untracked or staged changes. Commit or stash them, then plan again.

**"Your git pre-commit hook rejected Velora's commit"**
Git mode commits with your own git settings, so your hooks run. Velora rolled everything back; fix what the hook reports, or use copy mode. *"git commit did not finish within 120 s"* usually means commit signing is waiting for a passphrase.

**"Another Velora run is working on this project"**
Only one change runs at a time per project. Wait for the other window or agent to finish.

**"structured_project already exists and was not created by Velora"**
Velora only replaces folders it created. Rename or move yours, then run again.

**An import was "left unchanged", or a dynamic import is listed**
Imports Velora cannot rewrite safely, such as modules imported by a computed name, are listed in the output panel so you can update them by hand.

**Update Docs "kept" a file**
Docs you wrote, and Velora docs you edited, are never replaced. Delete the file (or your changes) and run Update Docs again to get Velora's version.

**Undo says the commit is "already part of" a branch**
Velora's branch was merged. Use `git revert` on the merge to go back.

---

## Known limitations

- Velora restructures **Python** projects.
- **Virtual and untrusted workspaces** are not supported.
- **The `editor` provider** needs an editor that shares its models with extensions (VS Code with Copilot). In Cursor and Windsurf, use their Agent with MCP.
- **Dynamic imports** (computed module names, `sys.path` changes) can't be rewritten automatically; Velora lists them for you.
- **Very large generated modules** (over 1 MB) are moved and checked but left out of the API reference.

---

## Release notes

See the [changelog](CHANGELOG.md). Upgrading from 1.x? Read [Upgrading from 1.x](CHANGELOG.md#upgrading-from-1x) first: Velora 2.0 needs **Python 3.11 or newer**.

Report bugs and ideas on [GitHub Issues](https://github.com/Ajayace03/velora-agent-vscode/issues).

---

## Owner

Velora is built and maintained by **Ajay Bharathi A** ([@Ajayace03](https://github.com/Ajayace03)), published by **Cryptarchs**.

## License

[MIT](https://github.com/Ajayace03/velora-agent-vscode/blob/HEAD/LICENSE)
