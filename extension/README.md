# Velora AI Agent

<div align="center">

![Velora AI Agent](images/banner_velora.png)

</div>
**An intelligent VS Code extension that transforms messy Python projects into well-structured, maintainable codebases using the power of Google Gemini AI.**

[![VS Code Marketplace](https://img.shields.io/badge/VS%20Code-Marketplace-blue?logo=visual-studio-code)](https://marketplace.visualstudio.com/items?itemName=cryptarchs.velora)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-2.0.0-brightgreen.svg)](CHANGELOG.md)

---

## Table of Contents

- [Overview](#overview)
- [Features](#features)
- [How It Works](#how-it-works)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Use Velora from Your AI Agent (MCP)](#use-velora-from-your-ai-agent-mcp)
- [Usage Guide](#usage-guide)
- [What the Agent Does](#what-the-agent-does)
- [Persona Guide](#persona-guide)
- [Troubleshooting](#troubleshooting)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)
- [Author](#author)

---

## Overview

Velora AI Agent is a VS Code extension designed to automatically analyze, restructure, and document Python projects. Whether you're a developer dealing with legacy code, a data scientist organizing experiment scripts, or a student building a portfolio — Velora does the heavy lifting for you.

It uses **Google Gemini AI** to intelligently propose a clean project structure tailored to your persona, refactors all Python imports to match the new layout (so nothing breaks), and generates professional documentation — all in one click.

---

## Features

- **AI-Powered Restructuring** — Gemini AI analyzes your project and proposes an optimal folder structure based on your role and goals.
- **Intelligent Import Refactoring** — Uses LibCST to rewrite absolute and relative imports between your modules so your code works in the new structure.
- **Safe by Design** — The AI's plan is checked before anything moves: every file is kept, nothing is written outside the output folder, and your original files are never modified.
- **Automated Documentation** — Generates a professional `README.md` and `PROJECT_WORKFLOW.md` tailored to your project (an existing README is kept as `README.original.md`).
- **Project File Generation** — Creates `pyproject.toml`, a GitHub Actions CI workflow, a pre-commit config, `.env.example`, `AGENTS.md` (a guide for contributors and AI assistants), `MIGRATION.md` (old path → new path) and a smoke test, plus `__init__.py` and `.gitignore` where needed. All from templates, no AI; your existing files are never overwritten.
- **Keeps the Project Current** — **Velora: Update Docs from the Code** rebuilds the README, API reference and data docs as the code changes (docs you wrote are kept), and **Velora: Place New Files (Sync)** moves new files into the layout with their imports rewritten. Both can be undone.
- **Persona-Driven Approach** — Customized for Developers, Data Scientists, Researchers, and Students.
- **Real-Time Progress Tracking** — Live output in the VS Code Output Channel so you can monitor every step.
- **Cancellation Support** — Cancel the agent at any time from the progress notification.
- **Smoke Testing** — Checks the restructured project's syntax and, if you opt in, runs its entry points.
- **Requirements Management** — Generates `requirements.txt` from the code's imports (Python files and notebooks), with exact versions from your project's virtual environment when it has one.
- **Token-Frugal AI** — At most two small AI calls per run, a token budget you control, and an estimate before every run. Velora never sends your file contents.
- **Secure API Key Storage** — Your Gemini key is kept in VS Code's secure storage, not in `settings.json`.

---

## How It Works

Velora runs a **3-phase AI agent pipeline**:

```
Phase 1: Discovery & Strategy
    ↓ Analyzes project files, dependencies, git status, environment
    ↓ Uses AI to generate an executive summary and strategy

Phase 2: Execution & Refactoring
    ↓ AI proposes file-to-folder mapping
    ↓ Refactors Python imports using LibCST
    ↓ Moves files to the new structure
    ↓ Generates requirements.txt

Phase 3: Documentation & Verification
    ↓ AST-based code analysis (classes, functions, entry points)
    ↓ Generates README.md and PROJECT_WORKFLOW.md via AI
    ↓ Generates project files (pyproject.toml, CI, pre-commit, .env.example, AGENTS.md, MIGRATION.md)
    ↓ Runs smoke tests to validate the result
```

The restructured project is saved in a `structured_project/` folder inside your workspace — **your original files are never modified**. Velora's intermediate files (discovery report, temporary copy) are kept in VS Code's extension storage, not in your project.

---

## Requirements

| Requirement | Minimum Version |
|-------------|----------------|
| **VS Code** | 1.85 or newer |
| **Python** | 3.11 or newer (3.9 and 3.10 no longer receive security updates) |
| **Google Gemini API Key** | Free from [Google AI Studio](https://aistudio.google.com/apikey) |

> **Note:** On the first run the extension creates a Python virtual environment and installs the agent's dependencies (later runs reuse it). You do not need to install anything manually.

---

## Installation

### From VS Code Marketplace

1. Open VS Code
2. Go to **Extensions** (`Ctrl+Shift+X`)
3. Search for **"Velora-Agent"**
4. Click **Install**

### Cursor, Windsurf, Antigravity, VSCodium and other VS Code–based editors

These editors install extensions from [Open VSX](https://open-vsx.org/extension/cryptarchs/velora): open **Extensions**, search for **Velora** and click **Install**.

### From the Command Line (any editor, CI)

```bash
pip install velora-agent
velora run --project-path path/to/project --persona Developer --offline
```

### From VSIX File (Manual Install)

1. Download the `.vsix` file from the [Releases](https://github.com/Ajayace03/velora-agent-vscode/releases) page
2. Open VS Code
3. Go to **Extensions** (`Ctrl+Shift+X`)
4. Click the **`...`** menu (top-right) → **Install from VSIX...**
5. Select the downloaded `.vsix` file

---

## Configuration

> **No API key? Use offline mode.** Set **`velora.provider`** to `offline` and Velora restructures your project with no AI at all: persona rules and an analysis of how your modules import each other decide the layout, and documentation is generated from templates. It is free, private and works without internet. The steps below are only needed for AI mode.

### Step 1: Get Your Google API Key

1. Visit [Google AI Studio](https://aistudio.google.com/apikey)
2. Sign in with your Google account
3. Click **"Create API Key"**
4. Copy the generated API key

### Step 2: Save the Key in VS Code

1. Open the Command Palette (`Ctrl+Shift+P`)
2. Run **`Velora: Set Google API Key`**
3. Paste your key. It is kept in VS Code's secure storage (your OS keychain), not in `settings.json`.

If you don't set a key beforehand, Velora asks for it on the first run. A key saved in the old `googleApiKey` setting is moved to secure storage automatically. To remove the stored key, run the same command and leave the box empty.

### Optional Settings

Search for **"Velora"** in Settings (`Ctrl+,`):

| Setting | Description | Default |
|---------|-------------|---------|
| `velora.provider` | `gemini` (AI plans the structure and writes docs) or `offline` (no AI, no key) | `gemini` |
| `velora.model` | The Gemini model Velora uses (dropdown with descriptions) | `gemini-4-hydrogen` |
| `velora.maxTokensPerRun` | Most AI tokens a run may use; a step that would exceed it uses its no-AI result instead. `0` = no limit. Typical runs use 2,000–5,000 tokens. | `10000` |
| `velora.customModel` | Any other Gemini model ID; overrides `velora.model` when set | *(empty)* |
| `velora.openaiCompatible.baseUrl` / `.model` | With `velora.provider` set to `openaiCompatible`: the server, e.g. `http://localhost:11434/v1` (Ollama), and the model name. Key: **Velora: Set OpenAI-Compatible API Key** (not needed for local servers) | *(empty)* |
| `velora.editorModel` | With `velora.provider` set to `editor`: the editor model family or ID to use (e.g. a Copilot model). Empty: the first one offered | *(empty)* |
| `velora.pythonPath` | Python 3.11+ used to create Velora's environment. Leave empty to detect it automatically. | *(empty)* |
| `velora.runEntryPoints` | Run the restructured project's entry points as a smoke test. **This executes your code**, so it is off by default. | `false` |
| `velora.verify.typeChecker` | `auto`: also ask pyright/basedpyright about broken imports when one is installed (it only reads code); `off`: skip it | `auto` |
| `velora.verify.runImportSmokeTest` | Also import every module, before and after, and report modules that only fail after the restructure. Runs on a scratch copy, but **executes your modules' top-level code**. | `false` |
| `velora.verify.runTests` | Also run pytest before and after and report tests that only fail after the restructure. Runs on a scratch copy, but **executes your tests**. | `false` |
| `velora.generate` | Which files to generate: `pyproject`, `importContract`, `ci`, `preCommit`, `envExample`, `agentsMd`, `testSkeleton`, `migration`. Existing files are never overwritten. | all on |
| `velora.verify.projectPython` | Python with your project's dependencies, for the two checks above. Empty: your `.venv`/`venv`/`env`, else Velora's own environment | *(empty)* |
| `velora.docs.depth` | `standard`, or `deep` for one more AI call that writes `docs/ARCHITECTURE.md`, folder guides and module summaries, fact-checked against the code | `standard` |
| `velora.defaultMode` | The apply mode the review panel selects first: `copy` or `git` (falls back to copy when the project is not a clean git repository) | `copy` |
| `velora.statusBar` | Show Velora in the status bar: what it is doing, and the last run's result and AI tokens | `true` |

Settings from Velora 1.x (`ai-project-refactorer.*`) are moved to the new names automatically.

---

## Use Velora from Your AI Agent (MCP)

Velora also works as an MCP server, so the agent in your editor (Cursor, VS Code agent mode with Copilot, Claude Code, Windsurf, …) can restructure a project for you. The agent's own model does the thinking, so **Velora uses no tokens and needs no API key**.

1. Run **Velora: Set Up MCP Server for AI Agents** once. Velora installs its environment and registers the server as `velora` (VS Code and Cursor register automatically; other editors show the `mcp.json` entry to paste).
2. Ask your agent, for example: *"Restructure this project with Velora using the Data Scientist layout, then show me what moved."*

The agent calls `velora_analyze` (local analysis and plan), optionally answers its planning prompt with `velora_plan`, then `velora_apply`, which verifies the result and generates the project files. Later, `velora_sync` places new files and `velora_update_docs` refreshes the docs. `velora_undo` reverts a run. From a terminal: `velora mcp`.

## Usage Guide

### Step-by-Step

1. **Open your project** — Open the Python project folder you want to refactor in VS Code.

2. **Launch the agent** — Open the Command Palette (`Ctrl+Shift+P`) and run:
   ```
   Velora: Start Project Refactoring
   ```

3. **Fill out the form** — A form opens where you can:
   - **Select your persona** — Developer, Data Scientist, Researcher, or Student
   - **Describe your pain points** — What problems are you facing?
   - **Define your goals** — What do you want the agent to accomplish?
   - **Set success metrics** — How will you measure if it worked?

4. **Plan** — Click **"Plan the restructure"**. Velora analyses the project and shows the plan; **nothing changes yet**.

5. **Review and edit** — Every move is listed by destination folder with a reason. Change any destination, tick *keep in place* for files that should not move, and choose where the result goes:
   - **Copy to `structured_project/`** — your original files stay untouched.
   - **Restructure in place on a new git branch** — available when the project is in a git repository with no uncommitted changes. Velora creates `velora/restructure-<time>`, moves the files (git keeps their history as renames) and commits once.

   Then click **Apply plan**.

5. **Monitor progress** — Check the **"Velora AI Agent"** Output Channel (bottom panel → dropdown → select "Velora AI Agent") for detailed real-time logs.

6. **Check the result** — Your restructured project will be in the `structured_project/` folder inside your workspace. Velora **verifies** it against your original project (see below), reports the project's **health score before and after** (0–100, with the reason for every point lost) and lists what it rewrote. **Review changes** opens side-by-side diffs of every rewritten file, and **Undo** removes the output folder or deletes the git branch (also available as `Velora: Undo Last Run`).

### Keeping the Project Current

After the restructure, keep working as usual. When the code has changed:

- **Velora: Update Docs from the Code** rebuilds the README, `PROJECT_WORKFLOW.md`, the API reference and the data, notebook and model docs from the code as it is now. Nothing moves. Only files Velora wrote are refreshed; a doc you wrote is kept. The docs check runs afterwards, and **Undo** puts the previous docs back (files you edited since are left alone).
- **Velora: Place New Files (Sync)** lists new files that are out of place (a module at the root, a test next to the code, a notebook, a data file) and where each would go. Untick any that should stay, press Enter, and Velora moves them, rewrites the imports and verifies the result. Files already in the layout never move. In a clean git repository this is one commit on `velora/sync-<time>`; otherwise the files are backed up so **Undo** can put them back.

When the workspace contains Velora's `structured_project/` copy, both commands ask which folder to use.

Files matched by your `.gitignore` (often large data folders) are not copied; the output panel says how many were skipped. If your code opens data files by path (for example `pd.read_csv("sales.csv")`) and those files moved, Velora lists each one so you can update the path.

### Verification

After applying a plan, Velora runs the same checks on your original project and on the result, and shows only the problems the restructure **introduced**. Problems your project already had are never counted against it.

| Check | What it finds | Runs your code? |
|---|---|---|
| Syntax | Files that no longer compile | No |
| Project imports | Imports of your own modules that resolve nowhere | No |
| Imported names | `from module import name` where `module` has no `name` | No |
| ruff | Undefined names (e.g. `pkg.mod.x` left behind), redefined or unused imports | No |
| pyright / basedpyright | Missing imports and unknown import symbols (when installed) | No |
| Import every module | Modules that fail to import only after the move (`velora.verify.runImportSmokeTest`) | Yes, on a scratch copy |
| pytest | Tests that fail only after the move (`velora.verify.runTests`) | Yes, on a scratch copy |

When an import broke, Velora **repairs** it before finishing: it points it at the module it imported in your original project, or at the one module that matches by name or defines the imported names. If several modules fit, one small AI call chooses between them (never anything else); offline, they are listed for you. Repaired files show up in **Review changes**. In git-branch mode, verification and repairs happen before the commit.

The result screen shows each check with its count before and after; click a new problem to open the file at that line. After editing the result, run **Velora: Verify the Last Run Again** (or `velora verify` in a terminal; exit code 0 means no new problems).

### Running the Restructured Project

Velora uses the standard Python **src layout**: your code lives in `src/<package>/`, and imports between your modules are rewritten to match (for example `from my_project.data.loader import load`). Install the project once, then run entry points as modules from the `structured_project` folder:

```bash
cd structured_project
pip install -e .              # once; makes the packages in src/ importable
python -m my_project.main     # instead of: python main.py
```

The generated `README.md` lists the exact commands for your project.

### Keyboard Shortcut

You can press **`Ctrl+Enter`** (or **`Cmd+Enter`** on macOS) inside the form to start the agent without clicking the button.

### Cancelling the Agent

If need to stop the agent mid-run, click the **Cancel** button on the progress notification in the bottom-right corner of VS Code.

---

## What the Agent Does

### Phase 1: Discovery & Strategy
- Scans the project directory and creates a file fingerprint (counts by type)
- Detects git status, branch, and remote information
- Parses existing dependency files (`requirements.txt`, `pyproject.toml`)
- Uses AI to cluster and analyze your pain points
- Generates an executive summary for the refactoring plan
- Checks feasibility (internet connectivity, disk space)

### Phase 2: Execution & Refactoring
- Categorizes all files (Python, Data, Config, Docs, Tests, etc.)
- Sends the file list (names only, not contents) to Gemini AI with persona-specific instructions
- Validates the AI response against a JSON schema, then checks the plan itself: files the AI left out keep their place, invented files are ignored, duplicate destinations are resolved, and paths outside the output folder are rejected
- Creates a temporary copy of your project (safety first)
- **Rewrites imports between your modules** (absolute and relative) using LibCST so nothing breaks
- Moves files to the new structure
- Keeps your `requirements.txt`, or generates one from the code's imports
- Saves a detailed refactoring report

### Phase 3: Documentation & Verification
- Performs deep AST-based code analysis (functions, classes, imports, entry points)
- Builds an internal dependency graph
- Generates minimal `__init__.py` files so every folder is a regular package
- Creates `main.py` if no entry point exists
- Generates `.gitignore`, `pyproject.toml` (with an import-linter contract when the subpackages are layered), a CI workflow, a pre-commit config, `.env.example`, `AGENTS.md`, `MIGRATION.md` and a smoke test (see the `velora.generate` setting)
- Uses AI to generate a professional `README.md` (keeping your existing one as `README.original.md`)
- Uses AI to generate a `PROJECT_WORKFLOW.md` (a compact code summary is sent, capped in size)
- Runs entry points as a smoke test if you turned on `runEntryPoints`

### Verification & Repair
- Checks the original project and the result the same way and reports only new problems (see [Verification](#verification))
- Repairs broken imports locally, with at most one small AI call to choose between candidates

---

## Persona Guide

The AI adapts its restructuring approach based on your selected persona:

| Persona | Focus | Structure Style |
|---------|-------|-----------------|
| **Developer** | Clean architecture, maintainability, testing | `src/` with sub-packages (`api`, `core`, `utils`), `tests/`, `docs/` |
| **Data Scientist** | Reproducibility, experiment tracking | `data/` (raw/processed), `notebooks/`, `src/`, `models/`, `reports/` |
| **Researcher** | Publication readiness, collaboration | `experiments/`, `src/`, `data/`, `results/`, `docs/` |
| **Student** | Simplicity, clarity, learning | Flat `src/` or `source/`, `data/`, minimal nesting |

---

## Troubleshooting

### "Velora needs a Google Gemini API key"
- Run **`Velora: Set Google API Key`** from the Command Palette and paste your key
- Verify the key is active at [Google AI Studio](https://aistudio.google.com/apikey)

### "No Python installation was found" / environment errors
- Ensure Python 3.11+ is installed: run `python --version` (or `py -3 --version` on Windows)
- If Python is in a non-standard place, set the **Python Path** setting to its full path
- On Debian/Ubuntu, install the venv module: `sudo apt install python3-venv`

### "Phase 1/2/3 failed"
- **Phase 1** (Discovery) — usually an invalid API key or no internet connection.
- **Phase 2** (Refactoring) — the AI response could not be used, or `structured_project` exists but was not created by Velora (rename or move it). See the output panel.
- **Phase 3** (Documentation) — see the output panel for the failing step.

### "structured_project already exists and was not created by Velora"
- Velora only replaces folders it created. Rename or move your own `structured_project` folder and run again.

### Smoke test warnings
- With `runEntryPoints` on, entry points can fail if they need external resources (databases, APIs, credentials) that aren't available during testing. Scripts still running after 10 seconds are stopped and not counted as failures.

### "Verification found new problems"
- Each problem is listed on the result screen and in the output panel; click one to open the file. Fix it in the result (or undo the run), then run **Velora: Verify the Last Run Again**.
- The import and test checks use your project's Python (`.venv`, `venv` or `env`, or `velora.verify.projectPython`). Without one, third-party imports fail in Velora's own environment; that happens before and after alike, so it does not count as new.
- A check marked *skipped* did not run (for example pytest is not installed in that Python); the reason is shown next to it.

### No requirements.txt was generated
- Velora writes one only when the code imports third-party packages and the project has none. Versions are pinned only when your project has a `.venv`, `venv` or `env` folder with the packages installed; otherwise the names are listed without versions.

### The generated CI fails
- It checks only errors that break code, import contracts and tests. A failing import contract means code now imports "upwards" between layers (see `AGENTS.md`); fix the import or edit the contract in `pyproject.toml`.

### An import was "left unchanged"
- Velora rewrites absolute, relative and dotted imports (including `import pkg.module` and its `pkg.module.x` uses). Imports it cannot resolve safely, such as names imported from one module that now live in several, are listed in the output panel so you can update them by hand.

### "Your git pre-commit hook rejected Velora's commit"
- Git mode commits with your own git settings, so your pre-commit hooks run. Velora rolled everything back; fix what the hook reports and run again, or use copy mode.
- "git commit did not finish within 120 s" usually means commit signing is waiting for a passphrase: unlock your key first, or use copy mode.

### "Another Velora run is working on this project"
- Only one change at a time per project (another window, an AI agent, a terminal). Wait for it to finish. A crashed run never leaves the project locked.

### Update Docs "kept" a file
- Docs you wrote, or Velora docs you edited, are never replaced. To get Velora's version back, delete the file (or your changes) and run Update Docs again.

### "Git-branch mode is not available"
- The project must be in a git repository with a current branch and no uncommitted, untracked or staged changes. Commit, stash or `.gitignore` them, then plan again.

### Undo says the commit is "already part of" a branch
- Velora's branch was merged. Undo only deletes unmerged branches; use `git revert` on the merge to go back.

---

## Roadmap

| Version | Planned Feature |
|---------|----------------|
| v1.3.0 | JavaScript / TypeScript project support |
| v1.4.0 | Custom template system for project structures |
| v1.5.0 | Team configuration sharing |
| v2.1.0 | Custom team templates (`.velora.yml`), run history in the panel, analyze-only mode |

---

## Contributing

Contributions are welcome! Here's how to get started:

1. **Fork** the repository
2. **Clone** your fork locally
3. **Make changes** in `extension/` (TypeScript) or `core/` (Python)
4. **Test**: run both test suites (see below) and press `F5` to launch the Extension Development Host
5. **Submit** a Pull Request

See the [repository README](https://github.com/Ajayace03/velora-agent-vscode#readme) for the development setup and project layout.

---

## License

This project is licensed under the [MIT License](LICENSE).

---

## Author

**Ajay Bharathi A**

| | |
|---|---|
| **Email** | [ajayak0304@gmail.com](mailto:ajayak0304@gmail.com) |
| **GitHub** | [github.com/Ajayace03](https://github.com/Ajayace03) |
| **LinkedIn** | [linkedin.com/in/ajay-bharathi](https://linkedin.com/in/ajay-bharathi-ace) |
| **Publisher** | Cryptarchs |

---

<div align="center">

**Made with dedication by Ajay Bharathi A**

*Transform your chaotic Python code into beautiful, maintainable projects with just a few clicks.*

</div>
