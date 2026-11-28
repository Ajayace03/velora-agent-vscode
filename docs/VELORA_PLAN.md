# Velora 2.0 — Product & Architecture Proposal

> **Status:** Implemented (milestones M0–M8 on branch `velora-2.0`; M8 added **Update Docs**, **`velora sync`**, the status bar, the walkthrough and `velora.defaultMode`); awaiting the manual editor checklist, the real-model evaluation and publishing ([docs/RELEASE.md](RELEASE.md)). Deviations from this proposal are marked **As built** where they occur. · **Proposed:** 22 November 2026 · **Target:** one complete release ("Velora 2.0").

Velora turns a messy Python project into a clean, documented, working one. It **restructures, documents and generates files** — it does not write application code. This proposal describes what Velora 2.0 is, how it works internally, which tools it uses, how it keeps AI token usage minimal, and how it runs in VS Code, Cursor and every other VS Code–based editor.

---

## Table of Contents

1. [Vision](#1-vision)
2. [Design Principles](#2-design-principles)
3. [Where Velora Stands Today](#3-where-velora-stands-today)
4. [System Architecture](#4-system-architecture)
5. [How It Works — The Pipeline](#5-how-it-works--the-pipeline)
6. [AI Calls — Exact Contracts](#6-ai-calls--exact-contracts)
7. [Token Strategy](#7-token-strategy)
8. [Models & Providers](#8-models--providers)
9. [Editor Support (VS Code, Cursor, Windsurf, Antigravity, …)](#9-editor-support)
10. [Integrations: MCP Server & CLI](#10-integrations-mcp-server--cli)
11. [User Experience](#11-user-experience)
12. [Feature Catalogue](#12-feature-catalogue)
13. [Tools & Dependencies](#13-tools--dependencies)
14. [Settings](#14-settings)
15. [Security & Privacy](#15-security--privacy)
16. [Quality: Testing, Evaluation & Metrics](#16-quality-testing-evaluation--metrics)
17. [Packaging & Distribution](#17-packaging--distribution)
18. [Repository Layout](#18-repository-layout)
19. [Implementation Plan (Milestones)](#19-implementation-plan-milestones)
20. [Risks & Mitigations](#20-risks--mitigations)
21. [Decisions Needed](#21-decisions-needed)
22. [Sources](#22-sources)

---

## 1. Vision

**"Restructure any Python project safely, with proof it still works — in any editor, for a few thousand tokens."**

Research found no existing tool that does what Velora does: an AI plans a full project restructure, then imports are rewritten across the whole project. Existing tools cover pieces only:

| Tool | What it does | What it lacks |
|---|---|---|
| FileMover Auto-Imports (~280 installs) | Rewrites imports when *you* move a file | No planning, no docs, no verification |
| reorder-python-imports, Important | Sort / clean imports | No restructuring |
| Sourcery | Code-level refactorings | No project structure |
| General agents (Claude Code, Copilot, Cursor agent) | Can move files on request | No guarantee imports still resolve; spend many tokens reading code |

Velora's edge is **safety and proof**: a reviewed plan, deterministic rewriting, and a verification step that shows the result works — at a tiny, predictable token cost.

---

## 2. Design Principles

1. **Code does the work; the AI only decides.** Everything that can be computed (scanning, analysis, placement rules, import rewriting, file generation, verification) runs locally for free. The AI is used for exactly two judgments: *how to group modules into folders* and *a short prose description of the project*.
2. **Never send file contents. Never write application code.** The AI sees compact summaries (names, symbol names, one-line docstrings). Generated files come from templates.
3. **Bounded, predictable cost.** Token usage stays roughly flat as projects grow, has a hard per-run cap, and is shown before the run starts.
4. **Nothing changes without approval.** The user sees and can edit the plan before any file moves. The original project is never modified (copy mode) or changes land on a separate git branch (git mode).
5. **Evidence, not claims.** A run is "successful" only when verification passes: every import resolves, syntax is valid, and (optionally) tests still pass.
6. **Works offline.** If no AI is available, Velora still produces a complete deterministic plan.
7. **Editor-neutral.** One core, three front-ends (editor extension, MCP server, CLI). Editor-specific APIs are optional extras detected at runtime.
8. **Modern defaults.** Python 3.11+, `pyproject.toml`, uv, ruff, pyright.

---

## 3. Where Velora Stands Today

### Already done (uncommitted work in this repository)
- All 5 critical bugs from the review fixed (import rewriting, Python 3.8–3.11 crash, unvalidated AI plan, broken requirements, unsafe paths).
- Secure API key storage, intermediate files outside the user's project, opt-in code execution, safe output-folder handling, single panel/run, redesigned themed webview with CSP.
- Minimum Python raised to 3.11 (3.9 and 3.10 are end-of-life); modern type hints, `tomllib`.
- 19 Python tests + 4 extension tests passing; clean 17-file package.

### Measured token usage today
Measured on generated projects with the AI faked (tokens ≈ characters ÷ 4):

| Project size | Prompt tokens (input) | Plan output only |
|---|---|---|
| 30 files | ~4,900 | ~840 |
| 160 files | ~20,500 | ~4,500 |
| 700 files | ~25,400 | **~20,300** |

Thinking tokens (billed as output) and docs output are *not* included, so real usage is higher. The three causes:
1. The docs step sends the same ~10k-token code summary **twice** (README + workflow) — 75–90% of all input.
2. The plan output **grows with every file**: a destination *and a reason* for each file, including 300 identical `.csv` files.
3. Two Phase-1 AI calls are cosmetic.

### Urgent external change
Google's changelog: from **1 December 2026**, requests to `gemini-2.5-flash` (today's default) are automatically routed to `gemini-3.5-flash-lite`, and newer models no longer accept `temperature` (replaced by `thinking_level`). See [Decisions Needed](#21-decisions-needed) about the currently published v1.1.0.

---

## 4. System Architecture

### 4.1 Overview

One Python core (**velora-core**) does all the work. Three thin front-ends talk to it.

```mermaid
flowchart LR
    subgraph Frontends
        EXT["Editor extension<br/>(VS Code, Cursor, Windsurf,<br/>Antigravity, Kiro, VSCodium)"]
        MCP["MCP server<br/>(any AI agent / editor)"]
        CLI["CLI<br/>(terminal, CI)"]
    end

    subgraph Core["velora-core (Python 3.11+)"]
        RPC["JSON-RPC session"]
        PIPE["Pipeline orchestrator"]
        SCAN["Scanner"]
        ANA["Analyzer<br/>(AST, import graph)"]
        RULES["Rules engine<br/>(persona templates)"]
        GROUP["Grouper<br/>(graph communities)"]
        PLAN["Planner"]
        APPLY["Applier<br/>(LibCST, git, copy)"]
        VER["Verifier<br/>(pyright, ruff, compileall)"]
        GEN["Generator<br/>(templates)"]
        DOC["Documenter"]
        BUD["Token budget"]
        PROV["Model providers"]
    end

    EXT -- "JSON-RPC over stdio" --> RPC
    MCP --> PIPE
    CLI --> PIPE
    RPC --> PIPE
    PIPE --> SCAN --> ANA --> RULES --> GROUP --> PLAN --> APPLY --> VER --> GEN --> DOC
    PLAN --> BUD
    DOC --> BUD
    BUD --> PROV
    PROV --> G["Gemini"]
    PROV --> O["OpenAI-compatible<br/>(OpenAI, OpenRouter,<br/>Ollama, LM Studio)"]
    PROV -.->|reverse request| EXT
    EXT -.->|"vscode.lm (Copilot), VS Code only"| HOST["Editor's models"]
```

### 4.2 Components

| Component | Responsibility | AI tokens |
|---|---|---|
| **Scanner** | File inventory; respects `.gitignore` and built-in ignore list; content hashes for caching | 0 |
| **Analyzer** | Per-file AST facts: top-level symbols, imports, entry points, docstring first line, data-file path literals, string module references, `os.getenv` names; notebooks; framework detection; import graph; cycles | 0 |
| **Rules engine** | Places obvious files using persona templates (YAML) and framework rules | 0 |
| **Grouper** | Clusters the remaining modules by import relationships into a small number of groups | 0 |
| **Planner** | Builds the compact prompt, calls the model once, expands group decisions into a per-file plan; falls back to a deterministic plan offline | 1 call |
| **Plan validator** | Safety and sanity checks (no escaping paths, no duplicates, valid package names, framework constraints) | 0 |
| **Applier** | Copy mode or git-branch mode; LibCST import rewriting; data path, notebook and config-file updates; transactional with rollback | 0 |
| **Verifier** | Compares *before* vs *after*: unresolved imports, syntax, lint; optional import smoke test and pytest | 0 |
| **Repairer** | Fixes verification failures deterministically; one optional small AI call with only the failing items | 0–1 call |
| **Generator** | `pyproject.toml`, `__init__.py`, `.gitignore`, ruff/pre-commit/CI configs, import-linter contract, `.env.example`, `AGENTS.md`, test skeletons — all templates | 0 |
| **Documenter** | README, PROJECT_WORKFLOW (with Mermaid architecture diagram), MIGRATION map — templates plus one short prose call | 1 call |
| **Token budget** | Estimates before sending, enforces the per-run cap, records actual usage | — |
| **Providers** | Gemini, OpenAI-compatible endpoints, and the host editor's models (reverse request) | — |

### 4.3 Extension ↔ core protocol

Today the extension passes CLI arguments and parses JSON lines. Velora 2.0 uses a **long-lived core process speaking JSON-RPC 2.0 over stdio**, so the extension can drive the steps interactively (analyze → review → apply) without restarting Python.

| Direction | Method | Purpose |
|---|---|---|
| ext → core | `session.open {projectPath, settings}` | Start a session; returns environment info |
| ext → core | `analyze` | Scan + analysis + rules + grouping; returns summary, health score, token estimate |
| ext → core | `plan {persona, goals}` | Produce the plan (AI or offline) |
| ext → core | `plan.validate {plan}` | Re-check a plan the user edited |
| ext → core | `apply {plan, mode}` | Apply in copy or git-branch mode |
| ext → core | `verify` / `repair` | Run checks; fix problems |
| ext → core | `generate` / `document` | Files and docs |
| ext → core | `undo {runId}` | Roll back a run |
| ext → core | `cancel` | Stop the current step (process-tree kill as fallback) |
| core → ext | `progress`, `log` (notifications) | Live status |
| core → ext | `llm.complete {messages, schema}` (request) | Lets the core use the editor's own models where available |

The same pipeline functions back the MCP server and the CLI.

---

## 5. How It Works — The Pipeline

### 5.1 End-to-end sequence

```mermaid
sequenceDiagram
    actor U as User
    participant E as Extension
    participant C as velora-core
    participant M as Model

    U->>E: Velora: Restructure Project
    E->>C: session.open + analyze
    C-->>E: summary, health score, token estimate (~3k)
    U->>E: persona + goals, Start
    E->>C: plan
    C->>M: AI call 1: group → folder (compact)
    M-->>C: folders for ~20 groups
    C-->>E: full plan (validated)
    U->>E: review tree, edit, Approve
    E->>C: apply (copy or git branch)
    C->>C: rewrite imports, data paths, notebooks, configs
    E->>C: verify
    C-->>E: 0 unresolved imports (or repair)
    E->>C: generate + document
    C->>M: AI call 2: short prose (structured)
    M-->>C: description, features, folder purposes
    C-->>E: done + report (tokens used, health before/after)
    E-->>U: Reveal / Open / View diff / Undo
```

### 5.2 Stages in detail

| # | Stage | What happens | AI |
|---|---|---|---|
| 0 | **Preflight** | Python/uv environment, workspace trust, git status, budget check, output folder safety | — |
| 1 | **Scan** | Inventory all files, skip ignored folders and `.gitignore` patterns, hash contents | — |
| 2 | **Analyze** | AST facts per file; import graph; cycles; framework detection (Django, Flask, FastAPI, Streamlit, notebooks-heavy data science); detect data-file references like `open("data.csv")` and string module references like `mock.patch("pkg.mod.x")` | — |
| 3 | **Rule placement** | Persona template places obvious files: tests → `tests/`, notebooks → `notebooks/`, data → `data/raw/`, configs/Dockerfile/README → root, docs → `docs/`. Framework rules keep, e.g., Django apps intact and `manage.py` at root | — |
| 4 | **Grouping** | Remaining modules clustered by import relationships (graph community detection). 400 modules → ~20–30 groups | — |
| 5 | **Plan** | One AI call decides group → folder. Offline/fallback: heuristic naming from shared prefixes and symbols | 1 |
| 6 | **Validate** | Safety rules (existing validator) + valid package names + framework constraints + "no stdlib shadowing at top level" | — |
| 7 | **Review** | UI tree diff with reasons; user edits destinations, excludes files, approves. (MCP: the host agent reviews.) | — |
| 8 | **Apply** | Copy to `structured_project/` **or** create branch `velora/restructure` and `git mv` (history kept). Rewrite imports (LibCST), data paths, notebook cells, `pyproject` entry points, Dockerfile/CI/Makefile paths. Transactional: any failure rolls back | — |
| 9 | **Verify** | Run checks on the original (baseline) and the result; only **new** problems count: unresolved imports (pyright), syntax (compileall), import-related lint (ruff F401/F811). Opt-in: import every module, run pytest | — |
| 10 | **Repair** | Deterministic fixes from the known mapping; if anything remains, one small AI call with only the failing groups (max 1 round) | 0–1 |
| 11 | **Generate** | Templates: `pyproject.toml`, `__init__.py`, `.gitignore`, ruff + pre-commit + GitHub Actions configs, import-linter contract, `.env.example`, `AGENTS.md`, test skeletons | — |
| 12 | **Document** | README + PROJECT_WORKFLOW + MIGRATION.md built from templates; one AI call writes only short prose fields | 1 |
| 13 | **Report** | Run report: what moved and why, verification results, health score before/after, actual tokens and estimated cost; saved with the plan for re-runs and undo | — |

**Typical run: 2 AI calls.** Worst case: 3. Offline: 0.

---

## 6. AI Calls — Exact Contracts

All calls use structured output (Pydantic `response_schema`), short length-limited fields, and a stable instruction prefix first (so the provider's automatic caching can reuse it). The SDK leaves `response.parsed` empty when a reply does not match the schema, so every call checks it, retries once, then falls back.

### Call 1 — `plan_groups` (required)

**Input (compact text, ~1.5–3k tokens regardless of project size):**
```
PERSONA: Data Scientist — rules: data/{raw,processed}, notebooks/, src/<pkg>/, scripts/, models/, reports/
GOALS: messy imports; no docs → clear src layout, reproducible pipeline
FRAMEWORK: none (pandas, sklearn, matplotlib detected)
ALREADY PLACED: tests/ (14), notebooks/ (9), data/raw/ (312 × *.csv), docs/ (3), root (5)
GROUPS TO PLACE:
g1 | loader, cleaner, schema | load_csv, clean_frame, Schema | → g3
g2 | train, evaluate, tune  | train_model, evaluate, GridConfig | → g1, g4
g3 | io_utils, paths         | read_parquet, PROJECT_ROOT
g4 | features, encoders      | build_features, OneHot | → g1
g5 | run_all, cli (entry)    | main
```

**Output schema:**
```python
class FolderAssignment(BaseModel):
    path: str = Field(max_length=80)              # e.g. "src/pipeline/data"
    groups: list[str]                             # e.g. ["g1", "g3"]
    reason: str = Field(max_length=100)           # one short reason per folder

class PlanResponse(BaseModel):
    folders: list[FolderAssignment] = Field(max_length=40)
    notes: list[str] = Field(default=[], max_length=3)
```
**Expected output:** ~300–600 tokens. **Thinking level:** medium.

### Call 2 — `repair` (only if verification still fails after local fixes)

Input: only the imports local repair could not decide, each with up to five local candidates (`1 | src/app/main.py:3 | from config import load | candidates: app.a.config, app.b.config`). Output: one choice per item, which must be one of its candidates (anything else is ignored). ~100–400 in / ~100 out. **Thinking:** low. Max 1 round.

> **As built (M4):** the repair call picks import targets instead of re-assigning folders. Files have already moved when verification runs, so changing folders would mean a second restructure; choosing between known modules is cheaper, can't invent paths, and is applied with the same LibCST rewriter as the move.

### Call 3 — `docs_prose` (required unless the user supplies prose or the host agent writes it)

**Input:** project name, persona, folder list with group names, entry points, top dependencies (~800–1,500 tokens).

**Output schema:**
```python
class DocsProse(BaseModel):
    description: str = Field(max_length=600)                      # ≤ ~80 words
    features: list[str] = Field(max_length=6)                     # each ≤ ~12 words
    folder_purposes: dict[str, str]                               # path → ≤ ~12 words
    workflow_overview: str = Field(max_length=900)                # ≤ ~120 words
```
~400–700 tokens out. **Thinking:** low. Both README.md and PROJECT_WORKFLOW.md are assembled from this one answer plus templates.

> **The compact prompt is also the MCP contract.** In host-agent mode (Cursor, Copilot, Claude Code calling Velora over MCP), Velora returns exactly the Call 1 input as a tool result and accepts the `PlanResponse` / `DocsProse` JSON back — so the host's model does the thinking and Velora spends **zero** tokens of its own.

---

## 7. Token Strategy

| Technique | Effect |
|---|---|
| Rule placement for obvious files | Most files never reach the AI |
| Graph grouping | Hundreds of modules → ~20–30 lines |
| Pattern collapsing | `data/: 312 × *.csv` is one line |
| Group-level output, per-folder reasons | Output no longer grows with file count |
| One docs call, short structured fields, templates for the rest | Removes the duplicated ~10k-token summary |
| No Phase-1 AI calls | Discovery report from templates |
| Deterministic repair first | Repair call rarely needed; sends only deltas |
| Low/medium `thinking_level` | Thinking tokens are billed as output |
| Stable prompt prefix | Benefits from implicit caching (explicit caching isn't offered on Gemini 4) |
| Saved plan + content hashes | Re-apply = 0 tokens; docs regenerate only if structure changed; incremental mode places only new files |
| Hierarchical fallback | If groups still exceed the cap, plan top-level groups first |
| Pre-flight estimate + hard cap | `maxTokensPerRun` (default 10,000); run refuses or degrades to offline plan if exceeded |
| Actual usage recorded | From the provider's usage metadata; shown in the report |

### Targets (to be confirmed by the evaluation corpus)

| Project size | Today (measured input + plan output, excl. thinking/docs) | Velora 2.0 target (all calls, incl. output) |
|---|---|---|
| 30 files | ~5.7k | **~2–3k** |
| 160 files | ~25k | **~3–4k** |
| 700 files | ~45k | **~4–6k** (roughly flat) |

---

## 8. Models & Providers

### 8.1 Provider abstraction

```python
class ModelProvider(Protocol):
    name: str
    def complete(self, prompt: str, schema: type[BaseModel] | None,
                 thinking: Literal["low", "medium", "high"]) -> ModelResult: ...
    def estimate_tokens(self, prompt: str) -> int: ...
```

| Provider | Works in | Notes |
|---|---|---|
| **Gemini** (default) | All editors, CLI | Google GenAI SDK; key in secure storage |
| **OpenAI-compatible** | All editors, CLI | Base URL + key: OpenAI, OpenRouter, **Ollama / LM Studio (local, private, free)** |
| **Host editor models** | VS Code only (`vscode.lm`, e.g. Copilot) | Via the `llm.complete` reverse request; feature-detected |
| **Host agent** (MCP) | Cursor, VS Code, Claude Code, Windsurf, … | The calling agent supplies the plan/prose; Velora spends no tokens |
| **Offline** | Everywhere | Deterministic plan + template docs, no AI |

### 8.2 Gemini model choice (as of 22 Nov 2026, from Google's official pages)

| Model ID | Tier | Use in Velora |
|---|---|---|
| `gemini-4-hydrogen` | Free tier available | **Proposed default** — "everyday coding and agentic work" |
| `gemini-3.5-flash-lite` | Free tier available | Budget option; likely enough for grouping + short prose (validate with corpus) |
| `gemini-3.8-flash` | Free until 31 Dec 2026, then paid | Alternative |
| `gemini-4-carbon` / `gemini-4-argon` | Paid | Optional "high quality" choice, never default |

The final default is chosen by the evaluation harness (§16): best success rate per token. The `model` setting becomes a dropdown with plain-language descriptions plus a custom value.

**API changes to apply:** remove `temperature`; use `thinking_level`; use `response_schema`; pin the SDK version.

---

## 9. Editor Support

All VS Code–based editors except VS Code itself install extensions from **Open VSX** (Microsoft's marketplace terms forbid other products from using it).

| Capability | VS Code | Cursor | Windsurf / Antigravity / Kiro / Trae / VSCodium |
|---|---|---|---|
| Velora panel, core pipeline, secure key storage | ✅ | ✅ | ✅ |
| Install source | VS Code Marketplace | Open VSX (via Cursor's proxy) | Open VSX |
| MCP server registration from the extension | ✅ `vscode.lm.registerMcpServerDefinitionProvider` | ✅ `vscode.cursor.mcp.registerServer` | Write `mcp.json` after user consent |
| `@velora` chat participant, Language Model Tools | ✅ | ❌ (not supported per Cursor forum) | ❌ / unverified |
| Use editor's models (`vscode.lm`) | ✅ | ❌ | ❌ |

**Rules for compatibility**
- **Detect features, not editor names**: check `vscode.cursor?.mcp?.registerServer`, `vscode.lm?.registerMcpServerDefinitionProvider`, etc.
- **Keep `engines.vscode` at or below Cursor's base** (reported as 1.105; forum posts mention a newer API level). If the minimum is too new, Cursor silently installs an older Velora.
- **Pin `@types/vscode` to the minimum engine version** (today 1.103 types vs 1.85 engine — the compiler would not catch too-new APIs).
- Test against the minimum VS Code version in CI, plus a manual checklist in Cursor and Windsurf.

---

## 10. Integrations: MCP Server & CLI

### 10.1 MCP server (`velora mcp`, stdio)

Exposes Velora to any AI agent. Tools are local and deterministic; the agent does the reasoning.

| Tool | Input | Output |
|---|---|---|
| `velora_analyze` | `projectPath`, `persona?`, `goals?` | Plan summary, health score, git state, the compact planning prompt + answer schema, docs schema |
| `velora_plan` | `projectPath`, `folders` (the agent's answer) | Validated plan (same rules as Velora's AI planner) |
| `velora_apply` | `planId`, `mode` (`copy` / `git`), `fileMapping?`, `docs?` | Run ID, generated files, verification report |
| `velora_verify` | `runId?` | Verification report |
| `velora_undo` | `runId?` | Result |
| `velora_history` | `projectPath` | Runs |

> **As built (M6):** `velora_validate_plan` became `velora_plan` (the agent sends its folder answer and gets a checked plan back), and generation runs inside `velora_apply` (the agent passes `docs` there), so a run is analyze → plan → apply. The server speaks the initialize-based protocol; 2026-era stateless clients probe `server/discover` and fall back to it, as that specification requires.

Registered automatically: VS Code (provider API), Cursor (`vscode.cursor.mcp.registerServer`), others via `mcp.json` with consent. Also runnable stand-alone: `uvx velora-agent mcp`.

### 10.2 CLI (`velora`)

```bash
velora analyze .                       # summary + health score + token estimate
velora plan . --persona developer      # writes .velora/plan.json
velora apply . --mode git-branch       # or --mode copy
velora verify .                        # exit code 0 = clean
velora docs .
velora run . --persona student --yes   # everything, non-interactive (CI)
```
Distributed on PyPI as `velora-agent` (name to be checked). Lets teams use Velora in terminals and CI, and in editors without the extension.

---

## 11. User Experience

### 11.1 Panel flow (stepper)

**Configure → Analyze → Review plan → Apply → Verify → Document → Done**

- **Analyze card:** file counts, detected framework, cycles found, health score, *"This run will use about 3,200 tokens (free tier)"*.
- **Review plan:** before/after tree, reason per folder, colour-coded moves; drag or rename destinations; exclude files; *Approve* button. Shows "imports that will be rewritten: 47".
- **Diff preview:** open any rewritten file side-by-side with the original (multi-file diff view if the current editor API allows — to be confirmed).
- **Verify card:** before/after table (unresolved imports, syntax errors, lint) — only *new* problems fail the run.
- **Done:** Reveal · Open in new window · View report · **Undo**.

### 11.2 Other surfaces
- Status bar item with run state and last token usage.
- Getting-started walkthrough (key setup, first run).
- Run history with re-apply and undo.
- Command palette: Restructure Project · Analyze Only · Re-apply Last Plan · Update Docs Only · Undo Last Run · Set API Key · Choose Model · Register MCP Server.

---

## 12. Feature Catalogue

**Legend:** ⭐ high impact · 🆓 zero AI tokens

### Restructuring
| Feature | Notes |
|---|---|
| ⭐🆓 Persona templates as YAML + **custom team templates** (`.velora.yml`) | Shareable structure conventions |
| ⭐🆓 Framework awareness | Django, Flask, FastAPI, Streamlit, data science layouts |
| ⭐🆓 Graph-based grouping | Modules that work together stay together |
| ⭐ Editable plan with approval | Nothing moves without consent |
| ⭐🆓 Git-branch mode with `git mv` | History kept; one reviewable commit; undo = delete branch |
| 🆓 Copy mode | For non-git projects (today's behaviour) |
| 🆓 Offline mode | Full deterministic plan without AI |
| 🆓 Incremental mode (`velora sync`) | Place only new files in an already-structured project |
| 🆓 Undo / re-apply | Saved plans and run history |

### Code-safety rewriting (all 🆓)
| Feature | Notes |
|---|---|
| ⭐ Absolute + relative imports, renamed modules | Done today |
| ⭐ `import pkg.mod` without alias | Rewrite every usage in the file (LibCST scope analysis) |
| ⭐ Data-file paths in code | `open("data.csv")` → `data/raw/data.csv`, or flagged |
| String module references | `mock.patch("…")`, `importlib.import_module("…")`, `__all__` |
| Notebooks (`.ipynb`) | Import rewriting inside code cells |
| Config references | `pyproject` entry points, Dockerfile `COPY`/`CMD`, CI workflows, Makefile paths |

### Verification
| Feature | Notes |
|---|---|
| ⭐🆓 Before/after baseline comparison | Messy projects already have errors; only new ones count |
| 🆓 pyright unresolved imports, ruff import lint, compileall | No code execution |
| 🆓 Opt-in import smoke test and pytest | Executes code — off by default |
| ⭐🆓 Project health score | Cycles, unresolved imports, folder sizes, docs coverage — before vs after |

### Generation (all 🆓 templates)
| Feature | Notes |
|---|---|
| ⭐ `pyproject.toml` (PEP 621) + optional `uv` lockfile | Replaces `setup.py` |
| ruff config, pre-commit, GitHub Actions CI | Modern tooling out of the box |
| ⭐ import-linter contract | Keeps the new layering enforced |
| ⭐ `.env.example` | From `os.getenv` / `os.environ` names found in code |
| ⭐ `AGENTS.md` | Explains the layout and commands to AI assistants (Cursor, Copilot, Claude Code, …) |
| Test skeletons | Templates only — no AI-written tests |

### Documentation
| Feature | Notes |
|---|---|
| ⭐ README + PROJECT_WORKFLOW from templates + one prose call | ~90% fewer doc tokens |
| ⭐🆓 Mermaid architecture diagram | Generated from the import graph |
| ⭐🆓 MIGRATION.md | Old path → new path table for teammates |
| 🆓 Run report | What moved, why, verification, tokens, cost |

### Platform
| Feature | Notes |
|---|---|
| ⭐ All VS Code–based editors | Open VSX + feature detection |
| ⭐ MCP server | Zero-token host-agent mode |
| CLI | Terminal and CI use |
| ⭐ Multiple providers incl. local Ollama | Privacy and cost choice |
| Token/cost meter + hard cap | Predictable spend |
| Opt-in telemetry | Respects the editor's telemetry setting |

---

## 13. Tools & Dependencies

### Python core
| Tool | Purpose | Why |
|---|---|---|
| `libcst` | Import and reference rewriting | Preserves formatting; supports modern syntax (Rope only supports syntax up to Python 3.10, so it is not used) |
| `ast` (stdlib) | Fast analysis | Free, no dependency |
| `networkx` | Graph communities, cycles | Louvain community detection for grouping |
| `pathspec` | `.gitignore`-aware scanning | Correct ignore semantics |
| `pydantic` | AI response schemas, plan files | Already a google-genai dependency |
| `google-genai` | Gemini provider | Pinned version |
| `openai` (or `httpx`) | OpenAI-compatible provider | Covers OpenAI, OpenRouter, Ollama, LM Studio |
| `mcp` | MCP server | Official Python SDK |
| `basedpyright` | Unresolved-import verification | pip-installable, CI-friendly |
| `ruff` | Import lint + generated config | Fast, single binary |
| ~~`pipreqs`~~ | requirements from imports | **Replaced in M5** by local detection (`generate/deps.py`): notebooks included, versions from the project's own environment, and Velora's environment shrinks from 85 to 34 packages |
| `uv` (optional, detected) | Fast env + lockfile generation | Also bootstraps Python when missing |
| `import-linter` | Only referenced in generated contracts | Keeps structure enforced |

All Python dependencies pinned with a lockfile (uv) and hashes.

### Extension
| Tool | Purpose |
|---|---|
| TypeScript, VS Code API (min engine ≤ Cursor's base) | Extension |
| `vscode-jsonrpc` | Protocol with the core |
| esbuild | Bundling (smaller, faster activation) |
| `@vscode/test-cli` + `@vscode/test-electron` | Tests against min + stable VS Code |
| `@vscode/vsce` + `ovsx` | Publish to VS Code Marketplace + Open VSX |

---

## 14. Settings

Settings move from `ai-project-refactorer.*` to `velora.*` (old values migrated automatically on first run).

| Setting | Default | Description |
|---|---|---|
| `velora.provider` | `gemini` | `gemini` · `openaiCompatible` · `editor` (VS Code only) · `offline` |
| `velora.model` | chosen by evaluation | Dropdown with descriptions + custom |
| `velora.openaiCompatible.baseUrl` | — | e.g. `http://localhost:11434/v1` for Ollama |
| `velora.maxTokensPerRun` | `10000` | Hard cap |
| `velora.mode` | `gitBranch` if git repo, else `copy` | Where changes go |
| `velora.template` | persona | Built-in or path to `.velora.yml` |
| `velora.verify.runImportSmokeTest` | `false` | Executes module top-level code |
| `velora.verify.runTests` | `false` | Runs pytest |
| `velora.privacy.level` | `symbols` | `names` (file/folder names only) · `symbols` (+ symbol names, docstring first lines) |
| `velora.generate.*` | on | Toggle pyproject, CI, pre-commit, AGENTS.md, .env.example, … |
| `velora.pythonPath` | auto | Python 3.11+ for the core environment |

---

## 15. Security & Privacy

- **What leaves the machine:** file/folder names, module and symbol names, docstring first lines (or only names with `privacy.level = names`). **Never** file contents. Strings that look like secrets are never included. Local provider (Ollama) keeps everything on the machine.
- **No code execution by default.** Import smoke tests and pytest are opt-in.
- **Workspace trust required**; untrusted workspaces are not supported.
- **Secrets** in the editor's secure storage, per provider.
- **Original files untouched** (copy mode) or isolated on a branch (git mode); transactional apply with rollback.
- **MCP server is local stdio only**; `mcp.json` written only after consent.
- **Supply chain:** pinned, hashed dependencies; claim the `cryptarchs` namespace on Open VSX early (researchers found AI editors recommending non-existent Open VSX extensions that attackers could register); signed releases.
- **Telemetry** opt-in, anonymous, respects `vscode.env.isTelemetryEnabled`.

---

## 16. Quality: Testing, Evaluation & Metrics

### Test layers
| Layer | What |
|---|---|
| Unit (Python) | Rewriter cases, rules, grouping, validator, templates, budget, protocol |
| Unit (TypeScript) | Input validation, feature detection, protocol client |
| Integration | Full pipeline with faked models; MCP tool round-trips; CLI exit codes |
| Extension | `vscode-test` against **minimum** and **stable** VS Code |
| Manual per release | Checklist in Cursor, Windsurf, Antigravity |
| Matrix (CI) | Windows · macOS · Linux × Python 3.11–3.14 |

### Evaluation corpus
15–20 real-world-style messy projects: flat scripts, notebook-heavy data science, Flask/FastAPI app, Django project, research code, a 700+ file repository, projects with existing errors.

**Core metrics (tracked per model, per change):**
| Metric | Target |
|---|---|
| Runs with **0 new unresolved imports** | ≥ 95% |
| Projects whose tests still pass (where tests exist) | ≥ 90% |
| Plans approved without edits | ≥ 70% |
| Tokens per run (median / p95) | ≤ 3k / ≤ 6k |
| Wall-clock time for 700 files | ≤ 2 min (excl. env setup) |

An evaluation harness runs the corpus against real models on demand and picks the default model by success rate per token.

---

## 17. Packaging & Distribution

| Channel | Artifact |
|---|---|
| VS Code Marketplace | `cryptarchs.velora` |
| Open VSX | `cryptarchs.velora` (Cursor, Windsurf, Antigravity, Kiro, Trae, VSCodium) |
| PyPI | `velora-agent` (core + CLI + MCP server) |
| GitHub Releases | `.vsix`, changelog, checksums |

One release workflow builds, tests, and publishes to all channels (`vsce publish` + `ovsx publish` + PyPI). README gets install sections per editor and an Open VSX badge.

---

## 18. Repository Layout

```
velora/
├── extension/                    # TypeScript editor extension
│   ├── src/
│   │   ├── extension.ts          # activation, commands
│   │   ├── core/                 # JSON-RPC client, process management
│   │   ├── features/             # feature detection, MCP registration per editor
│   │   ├── providers/            # vscode.lm bridge (VS Code only)
│   │   ├── ui/                   # stepper webview, plan tree, diff, status bar
│   │   └── secrets.ts
│   ├── test/
│   └── package.json
├── core/                         # Python package: velora-agent
│   ├── pyproject.toml            # uv-managed, pinned
│   ├── src/velora/
│   │   ├── pipeline.py           # orchestrator
│   │   ├── scan.py
│   │   ├── analyze/              # ast_facts, graph, frameworks, references
│   │   ├── rules/                # engine + personas/*.yml
│   │   ├── grouping.py
│   │   ├── planner.py            # compact prompt, offline fallback
│   │   ├── validate.py
│   │   ├── apply/                # imports (LibCST), data_paths, notebooks, configs, git, copy
│   │   ├── verify/               # baseline, pyright, ruff, compileall, smoke, pytest
│   │   ├── repair.py
│   │   ├── generate/             # templates/*
│   │   ├── docs/                 # templates + prose call + mermaid
│   │   ├── budget.py
│   │   ├── providers/            # gemini, openai_compat, host, offline
│   │   ├── protocol/             # JSON-RPC server
│   │   ├── mcp_server.py
│   │   └── cli.py
│   └── tests/
├── corpus/                       # evaluation projects + harness
├── docs/                         # this proposal, architecture notes
└── .github/workflows/            # CI matrix, release
```

---

## 19. Implementation Plan (Milestones)

Internal milestones toward **one** release. Each has exit criteria; the release happens only when all are met. Effort is a rough estimate for one developer.

| # | Milestone | Scope | Exit criteria | Effort |
|---|---|---|---|---|
| **M0** | Foundation | Commit current fixes; restructure into `core/` package + `extension/`; JSON-RPC protocol; provider abstraction; model migration (`thinking_level`, schemas, no `temperature`); pinned deps; settings migration to `velora.*`; pin `@types/vscode` | All existing tests pass on the new layout; Gemini 4 call works end-to-end | 1–1.5 wk |
| **M1** | Local intelligence | Scanner (`.gitignore`), analyzer facts, framework detection, rules engine + YAML personas, grouping, offline planner, health score | Offline mode restructures the corpus with 0 AI calls | 2 wk |
| **M2** | Token-minimal AI | Compact Call 1 + Call 3, budget estimate + cap, usage recording, hierarchical fallback | Median ≤ 3k tokens on corpus; plan quality ≥ offline baseline | 1 wk |
| **M3** | Review & apply | Stepper UI, editable plan tree, diff preview, git-branch mode, transactional apply + undo, extended rewrites (alias-less imports, data paths, notebooks, configs) | Every corpus project applies and undoes cleanly in both modes | 2–2.5 wk |
| **M4** | Verify & repair | Baseline comparison, pyright/ruff/compileall, opt-in smoke + pytest, deterministic repair, Call 2 | ≥ 95% runs with 0 new unresolved imports | 1–1.5 wk |
| **M5** | Generate & document | pyproject/uv, CI, pre-commit, ruff, import-linter, `.env.example`, `AGENTS.md`, test skeletons, README/WORKFLOW/MIGRATION, Mermaid | Generated projects pass their own CI config | 1 wk |
| **M6** | Integrations | MCP server + per-editor registration, CLI, OpenAI-compatible + `vscode.lm` providers, feature detection | MCP flow works in VS Code and Cursor; CLI `run --yes` works in CI | 1.5–2 wk |
| **M7** | Hardening & launch | Evaluation harness + default model choice, OS/Python/editor matrix, performance, security review, docs site/README, Open VSX namespace, release workflow | All metrics in §16 met; manual checklist passed in Cursor/Windsurf | 1.5 wk |
| **M8** | Keep it current *(added)* | Update Docs Only (`velora docs`), incremental mode (`velora sync`), status bar item, getting-started walkthrough, default apply mode | A docs update and a sync apply, verify and undo cleanly on a restructured corpus project | 1 wk |

**Total: roughly 11–13 weeks** of focused work.

```mermaid
flowchart LR
    M0 --> M1 --> M2 --> M3 --> M4 --> M5 --> M7 --> M8
    M0 --> M6 --> M7
    M1 --> M6
```

---

## 20. Risks & Mitigations

| Risk | Mitigation |
|---|---|
| Model IDs/pricing change again | Provider abstraction, model dropdown, evaluation harness re-picks default |
| Cursor MCP API bugs (forum reports of "0 tools") | Fallback to `mcp.json`; manual test checklist; feature detection |
| Dynamic imports/`sys.path` hacks the rewriter can't see | Flag in report; verification catches unresolved names; never silently ignore |
| pyright slow on large repos | Check only changed files and their importers; cache baseline |
| Python environment setup failures | uv bootstrap; clear messages; offline wheel cache |
| AI returns invalid plan | Schema + validator + one retry + offline fallback |
| Windows path/case issues | Case-insensitive collision checks (exists), OS matrix in CI |
| Scope creep (it's one big release) | Exit criteria per milestone; features marked optional can slip without blocking release |

---

## 21. Decisions Needed

1. **Published v1.1.0 users and 1 Dec 2026.** Today's Marketplace version calls `gemini-2.5-flash` (rerouted to `gemini-3.5-flash-lite` on 1 Dec) and sends `temperature` (removed in newer models). *Recommendation:* a one-line hotfix changing the model ID before 1 Dec, even though the main work ships as one release.
2. **Default mode:** git-branch (recommended for git repos) or copy.
3. **Default model:** decided by the evaluation harness — or fix `gemini-4-hydrogen` now?
4. **PyPI/CLI name:** `velora-agent` availability.
5. **Repository restructure** into `extension/` + `core/` (recommended) vs keeping today's layout.
6. **Telemetry:** include opt-in anonymous metrics, or none.
7. **Minimum editor version:** keep `engines.vscode` at 1.85 or raise to ~1.100 (still below Cursor's base) to use newer APIs.

---

## 22. Sources

**Gemini API:** [Changelog](https://ai.google.dev/gemini-api/docs/changelog) · [Models](https://ai.google.dev/gemini-api/docs/models) · [Structured outputs](https://ai.google.dev/gemini-api/docs/structured-output?lang=node) · [python-genai structured outputs](https://deepwiki.com/googleapis/python-genai/3.5-structured-outputs-and-response-schemas) · [Model lifecycle (Google Cloud)](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/model-versions) · [Pricing overview](https://benchlm.ai/google/api-pricing)

**VS Code APIs:** [Language Model API](https://code.visualstudio.com/api/extension-guides/ai/language-model) · [Language Model Tools](https://code.visualstudio.com/api/extension-guides/ai/tools) · [AI extensibility overview](https://code.visualstudio.com/api/extension-guides/ai/ai-extensibility-overview) · [MCP servers](https://code.visualstudio.com/api/extension-guides/ai/mcp) · [Beyond MCP (Ken Muse)](https://www.kenmuse.com/blog/beyond-mcp-vs-code-ai-extension-apis/) · [WorkspaceEditEntryMetadata](https://vscode-api.js.org/interfaces/vscode.WorkspaceEditEntryMetadata.html)

**Cursor & forks:** [Cursor MCP extension API](https://cursor.com/docs/context/mcp-extension-api) · [Cursor extension API](https://cursor.com/docs/extension-api) · [Cursor: Language Model Tools support](https://forum.cursor.com/t/support-for-language-model-tools/152071/5) · [Cursor API base 1.105.1](https://forum.cursor.com/t/request-upgrade-vs-code-extension-api-base-beyond-1-105-1/164443) · [Cursor MCP "0 tools" report](https://forum.cursor.com/t/cursor-ide-mcp-server-provided-by-extension-displays-0-tools/169322) · [Publish to Open VSX for Cursor](https://tech-insider.org/publish-vscode-extension-open-vsx-cursor-2026/) · [Open VSX powering AI IDEs](https://byteiota.com/open-vsx-1-0-the-registry-powering-every-ai-ide-that-isnt-vs-code/) · [Open VSX (Wikipedia)](https://en.wikipedia.org/wiki/Open_VSX) · [Forks recommending missing extensions](https://thehackernews.com/2026/01/vs-code-forks-recommend-missing.html?m=1)

**Python tooling:** [LibCST codemods](https://libcst.readthedocs.io/en/latest/codemods.html) · [Rope overview](https://rope.readthedocs.io/en/latest/overview.html) · [import-linter layers](https://import-linter.readthedocs.io/en/stable/contract_types/layers/) · [uv: pip to project](https://docs.astral.sh/uv/guides/migration/pip-to-project/) · [basedpyright](https://pypi.org/project/basedpyright/1.9.1/) · [Ruff](https://github.com/charliermarsh/ruff)

**Agent design:** [Aider repo map](https://aider.chat/docs/repomap.html) · [Coding agent architectures (arXiv)](https://arxiv.org/pdf/2604.03515) · [Harness engineering study (arXiv)](https://arxiv.org/pdf/2609.00006) · [Build-verify loop](https://regolo.ai/the-build-verify-loop-stop-your-ai-agent-from-claiming-victory-before-the-tests-pass/) · [Agentic coding workflow 2026](https://www.futureproofing.dev/resources/ai-native-team/agentic-coding-workflow-2026)

**Related tools:** [FileMover Auto-Imports](https://marketplace.visualstudio.com/items?itemName=FelixArnold.filemover-auto-imports) · [Sourcery](https://www.sourcery.ai/blog/sourcery-vscode) · [reorder-python-imports](https://marketplace.visualstudio.com/items?itemName=thebutlah.reorder-python-imports)
