# Velora AI Agent

<div align="center">

![Velora AI Agent](images/banner_velora.png)

</div>
**An intelligent VS Code extension that transforms messy Python projects into well-structured, maintainable codebases using the power of Google Gemini AI.**

[![VS Code Marketplace](https://img.shields.io/badge/VS%20Code-Marketplace-blue?logo=visual-studio-code)](https://marketplace.visualstudio.com/items?itemName=cryptarchs.velora)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-1.2.0-brightgreen.svg)](CHANGELOG.md)

---

## Table of Contents

- [Overview](#overview)
- [Features](#features)
- [How It Works](#how-it-works)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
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
- **Missing File Generation** — Auto-creates `__init__.py`, `.gitignore`, `setup.py`, and `main.py` where needed.
- **Persona-Driven Approach** — Customized for Developers, Data Scientists, Researchers, and Students.
- **Real-Time Progress Tracking** — Live output in the VS Code Output Channel so you can monitor every step.
- **Cancellation Support** — Cancel the agent at any time from the progress notification.
- **Smoke Testing** — Checks the restructured project's syntax and, if you opt in, runs its entry points.
- **Requirements Management** — Generates `requirements.txt` from the new project's imports.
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
    ↓ Creates missing files (__init__.py, .gitignore, setup.py)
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

### From VSIX File (Manual Install)

1. Download the `.vsix` file from the [Releases](https://github.com/Ajayace03/velora-agent-vscode/releases) page
2. Open VS Code
3. Go to **Extensions** (`Ctrl+Shift+X`)
4. Click the **`...`** menu (top-right) → **Install from VSIX...**
5. Select the downloaded `.vsix` file

---

## Configuration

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

Search for **"AI Project Refactorer"** in Settings (`Ctrl+,`):

| Setting | Description | Default |
|---------|-------------|---------|
| `ai-project-refactorer.pythonPath` | Python 3.11+ used to create the agent's environment. Leave empty to detect it automatically. | *(empty)* |
| `ai-project-refactorer.model` | The Gemini model the agent uses | `gemini-2.5-flash` |
| `ai-project-refactorer.runEntryPoints` | Run the restructured project's entry points as a smoke test. **This executes your code**, so it is off by default. | `false` |

---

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

4. **Start the agent** — Click **"Start Velora"** and watch the transformation begin.

5. **Monitor progress** — Check the **"Velora AI Agent"** Output Channel (bottom panel → dropdown → select "Velora AI Agent") for detailed real-time logs.

6. **Review the output** — Your restructured project will be in the `structured_project/` folder inside your workspace. When it finishes, Velora offers to reveal it or open it in a new window.

### Running the Restructured Project

Velora rewrites imports between your modules relative to the project folder (for example `from src.core.utils import add`). Run entry points **from the `structured_project` folder as modules**:

```bash
cd structured_project
python -m src.main          # instead of: python src/main.py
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
- Generates `requirements.txt` from the code's imports (falls back to your original one)
- Saves a detailed refactoring report

### Phase 3: Documentation & Verification
- Performs deep AST-based code analysis (functions, classes, imports, entry points)
- Builds an internal dependency graph
- Generates minimal `__init__.py` files so every folder is a regular package
- Creates `main.py` if no entry point exists
- Generates `.gitignore` and `setup.py`
- Uses AI to generate a professional `README.md` (keeping your existing one as `README.original.md`)
- Uses AI to generate a `PROJECT_WORKFLOW.md` (a compact code summary is sent, capped in size)
- Runs smoke tests: a syntax check of every file, plus running entry points if you turned on `runEntryPoints`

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

### "pipreqs failed"
- This is a non-critical warning. Velora keeps your project's original `requirements.txt` instead.

### An import was "left unchanged"
- A few import forms (such as `import pkg.module` without `as`) can't be rewritten automatically. The output panel lists each one so you can update it by hand.

---

## Roadmap

| Version | Planned Feature |
|---------|----------------|
| v1.3.0 | JavaScript / TypeScript project support |
| v1.4.0 | Custom template system for project structures |
| v1.5.0 | Team configuration sharing |
| v2.0.0 | Incremental updates for already-structured projects |

---

## Contributing

Contributions are welcome! Here's how to get started:

1. **Fork** the repository
2. **Clone** your fork locally
3. **Install dependencies**: `npm install`
4. **Make changes** in the `src/` (TypeScript) or `agent/` (Python) directories
5. **Compile**: `npm run compile`
6. **Test**: Run the agent tests (see below) and press `F5` in VS Code to launch the Extension Development Host
7. **Submit** a Pull Request

### Development Setup

```bash
# Clone the repo
git clone https://github.com/Ajayace03/velora-agent-vscode.git
cd velora-agent-vscode

# Install Node.js dependencies
npm install

# Compile TypeScript
npm run compile

# Watch for changes (auto-recompile)
npm run watch

# Launch extension in dev mode
# Press F5 in VS Code

# Run the agent's Python tests (in a venv with agent/requirements.txt installed)
cd agent
python -m unittest discover -s tests -v

# Run the extension tests (downloads a test copy of VS Code)
npm test
```

### Project Structure

```
velora/
├── src/
│   ├── extension.ts           # VS Code extension entry point (commands, panel)
│   ├── agentRunner.ts         # Runs the Python agent and parses its progress
│   ├── pythonEnv.ts           # Finds Python, creates and caches the agent's venv
│   ├── apiKey.ts              # API key in VS Code secure storage
│   ├── process.ts             # Child-process helpers
│   ├── webview.ts             # The form UI
│   └── test/                  # Extension tests
├── agent/
│   ├── run_agent.py           # Orchestrator (runs all 3 phases)
│   ├── common.py              # Shared configuration and helpers
│   ├── phase1_discovery.py    # Phase 1: Discovery & Strategy
│   ├── phase2_restructure.py  # Phase 2: Execution & Refactoring
│   ├── phase3_documentation.py# Phase 3: Documentation & Verification
│   ├── tests/                 # Agent tests (unittest)
│   └── requirements.txt       # Python dependencies
├── images/
│   └── icon.png               # Extension icon
├── package.json               # Extension manifest
├── tsconfig.json              # TypeScript configuration
└── README.md                  # This file
```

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
