# Velora 2.0 — Generation Plan: Docs That Fit the Project

> **Status:** Implemented (G1–G6 on branch `velora-2.0`). Offline on the 15-project corpus: docs coverage 100%, docs checks clean in every run. · Proposed 23 November 2026 · Scope: what Velora generates after a restructure (README, reference docs, folder docs, `__init__.py` docstrings, data/notebook/model docs) and how the AI helps without writing code or burning tokens.

## 1. The problem, from the user's side

After a restructure, the user opens the result and asks three things: *what is this project, how do I run it, and where is everything?* Today Velora answers with documents that are correct but generic. On `fastapi_service` (a real run with Copilot's GPT-4o mini, 1,511 tokens):

| What the user needs | What Velora generated |
|---|---|
| "What are the API endpoints?" | Nothing: the README doesn't mention `GET /users/` or `GET /items/` |
| "What do I configure?" | `.env.example` lists `DATABASE_URL`, `PAGE_LIMIT`, `DEBUG`, but the README doesn't say what they do or their defaults (`sqlite:///app.db`, `20`) |
| "How do I start it?" | No `uvicorn …app:app` command (no `__main__` entry point was found) |
| "What's in each package?" | Each `__init__.py` says only `"""models package."""` |
| "What does each function do?" | No reference: you have to open every file |

The fix isn't longer prose. It's **project-specific facts**, gathered locally from the code at no token cost, laid out the way readers look for them, with the AI writing only the short explanations that need understanding.

## 2. Principles

1. **Facts from the code, not from the model.** Every command, endpoint, setting, symbol and path in a generated document is extracted locally (`ast`, the import graph, file headers) and is true by construction. The AI never invents a command or an API.
2. **The AI explains; it doesn't enumerate.** It writes short, length-limited prose (what a folder is for, how the parts work together) from a compact fact sheet. It never sees file contents (unchanged from today).
3. **Shaped by the kind of project.** A FastAPI service, a data-science repo and a student's scripts need different documents.
4. **Organised by what the reader is doing** ([Diátaxis](https://diataxis.fr/)): the README is the quick start and how-to, `docs/reference/` is the reference you consult, and `docs/ARCHITECTURE.md` is the explanation.
5. **Never overwrite, never write application code.** Existing files are kept (as today). Velora writes docs and docstrings for *packages*, never function bodies, and stops generating the placeholder `main.py` (already removed).
6. **Verified like code.** Generated docs are checked: every command points at a real entry point, every link resolves, every public symbol appears in the reference.

## 3. Project profiles (detected locally)

| Profile | Detected by | Readers want first |
|---|---|---|
| **Web API** | `fastapi`, `flask`, `django` imports, route decorators, `urls.py` | Endpoints, how to start the server, configuration |
| **CLI tool** | `argparse`/`click`/`typer` with `main()`, console scripts | Commands and options, install |
| **Library / package** | Packages with public functions/classes, no app entry point | API reference, install, examples from docstrings |
| **Data science / ML** | pandas/sklearn/torch, notebooks, `data/`, model files | Data description, how to run the pipeline, notebooks index, model info |
| **Research** | Researcher persona, experiment scripts, results | How to reproduce, environment, how to cite |
| **Student / scripts** | Student persona, loose runnable scripts | What each script does and how to run it |

A project can have several profiles (e.g. FastAPI plus data). Each adds its sections.

## 4. What gets generated

✅ = generated · ○ = only when the facts exist · — = not generated

| File | Web API | CLI | Library | Data/ML | Research | Student |
|---|---|---|---|---|---|---|
| `README.md` (profile-shaped, §5.2) | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| `docs/reference/` (API reference, §5.1) | ✅ | ✅ | ✅ | ✅ | ✅ | ○ |
| `docs/reference/endpoints.md` | ✅ | — | — | ○ | — | — |
| `docs/reference/cli.md` | ○ | ✅ | ○ | ○ | ○ | — |
| `docs/reference/configuration.md` (env vars, config files) | ✅ | ✅ | ○ | ✅ | ✅ | ○ |
| `docs/ARCHITECTURE.md` (explanation + diagram, §5.3) | ✅ | ✅ | ✅ | ✅ | ✅ | — |
| `__init__.py` package docstrings (§5.4) | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| `data/README.md` (data dictionary, §5.5) | ○ | ○ | — | ✅ | ✅ | ○ |
| `notebooks/README.md` (notebook index) | — | — | — | ✅ | ○ | ○ |
| `models/README.md` (model card skeleton) | — | — | — | ✅ | ○ | — |
| `CITATION.cff` | — | — | — | — | ✅ | — |
| `CHANGELOG.md` (with the restructure as the first entry) | ✅ | ✅ | ✅ | ○ | ○ | — |
| `CONTRIBUTING.md` (real dev commands) | ✅ | ✅ | ✅ | ○ | ○ | — |
| Existing: pyproject, CI, pre-commit, `.env.example`, `AGENTS.md`, `MIGRATION.md`, `PROJECT_WORKFLOW.md` | as today |||||

`PROJECT_WORKFLOW.md` becomes `docs/ARCHITECTURE.md` (with a redirect line in the old name for one release), so docs live in one place.

## 5. The pieces in detail

### 5.1 API reference — `docs/reference/` (0 tokens)

Built from `ast`, one page per top-level package plus an index:

- **Per module:** the module docstring (first paragraph), then
  - **classes:** bases, the first docstring paragraph, public methods with full signatures (type hints, defaults), properties;
  - **functions:** signature, first docstring paragraph, raises (from `raise` statements), decorators;
  - **constants:** public `UPPER_CASE` names with their literal values when short;
  - each item links to its source (`src/shop/billing.py#L42`).
- **Public API rules:** `__all__` when present; otherwise names not starting with `_`. Private modules (`_x.py`) are skipped.
- **Undocumented items are listed honestly** ("no docstring"), and the reference page shows a docstring-coverage figure, reusing the health score's metric.
- **Endpoints (`endpoints.md`), from decorators and routing calls:**
  - FastAPI: `@app.get/post/...`, `APIRouter(prefix=...)`, and `include_router(..., prefix=...)`, all resolved to full paths
  - Flask: `@app.route(path, methods=[...])` and blueprints with `url_prefix`
  - Django: `path()` / `re_path()` in `urls.py`, including `include()`

  Table columns: method · path · handler · file:line · the handler's docstring line.
- **CLI (`cli.md`):** `argparse` sub-commands and options (name, type, default, help), and `click`/`typer` decorators.
- **Configuration (`configuration.md`):** every `os.getenv` / `os.environ[...]`, with its **default from the code**, whether it's required (no default) and where it's read; plus config files the code opens (`config.json`, `settings.yaml`) and their top-level keys.
- **Optional docs site:** `mkdocs.yml` with Material + mkdocstrings, so `mkdocs serve` renders the reference from docstrings. It's opt-in, because it adds a dev dependency.

### 5.2 A README that fits the project (facts 0 tokens; prose in the existing docs call)

Order follows common practice: title and one-line description first, then quick start, usage, configuration, structure, development, docs, license. Sections appear only when there are facts for them:

1. **Title + one-line description** (AI, ≤ 160 chars) + badges: CI (when the workflow was generated), Python version (from `requires-python`), license (when a `LICENSE` exists).
2. **Features:** up to 6 bullets (AI), each grounded in a module or endpoint name from the fact sheet.
3. **Quick start:** three real commands: create a venv, install (`pip install -e .` / `-r requirements.txt`), run. "Run" by profile:
   - web: `uvicorn shop.app:app --reload` / `flask --app shop.app run` / `python manage.py runserver`
   - CLI: the console-script name
   - scripts: `python scripts/train.py`
   - library: an import example built from the public API
4. **Usage:**
   - web: the endpoints table (short form; full in the reference)
   - CLI: the commands with their options
   - data/ML: the pipeline order inferred from the import graph and scripts, e.g. `load_data → clean_data → train_model → evaluate`
5. **Configuration:** the env-var table (name · default · required · used in) and the config files.
6. **Project structure:** a folder guide (one line per folder: Velora's reasons plus the AI's purposes) and a short tree.
7. **Development:** tests, lint, pre-commit and import contracts, the same commands as CI.
8. **Documentation:** links to the reference, architecture, `AGENTS.md`, `MIGRATION.md`.
9. **License:** names the existing license, or says "no license file yet". Velora never picks a license.
10. **Table of contents** when there are more than 6 sections.

An existing README is still kept as `README.original.md`. Its first paragraph and any "Usage"/"Examples" section are carried into the new README, quoted as the author's own text, instead of being lost.

### 5.3 Deeper AI-written docs (opt-in: `velora.docs.depth = "deep"`)

One additional structured call, only in deep mode, with the same token discipline as the others.

- **Input:** a fact sheet, not code (about 1.5–3k characters):
  - each folder with its modules, public symbols (≤ 6 per module) and docstring first lines
  - the folder-to-folder import edges
  - the endpoints, commands and entry points
- **Output schema (length-limited):**
  ```python
  class DeepDocs(BaseModel):
      architecture: str = Field(max_length=1500)          # how the parts work together
      folder_guides: list[FolderGuide] = Field(max_length=20)   # folder -> 2-3 sentences
      module_summaries: list[ModuleSummary] = Field(max_length=30)  # key module -> 1-2 sentences
      getting_started: str = Field(max_length=700)        # a short walkthrough for a new contributor
  ```
- **Where it goes:**
  - `docs/ARCHITECTURE.md`: the explanation plus the Mermaid diagram that exists today
  - the README folder guide
  - module summaries at the top of each reference page
  - `__init__.py` docstrings
- **Guardrails:**
  - output is checked against the fact sheet: a module, folder or symbol name the AI mentions must exist, or the sentence is dropped
  - "key modules" means the most imported ones plus the entry points, capped at 30
- **Cost:** about 1–2.5k tokens on top of today's ~1.5–3k. It's opt-in so the default run stays within the evaluation targets (≤ 3k median, ≤ 6k p95). Offline, over budget, or with a busy provider, the same documents are built from facts alone.

### 5.4 `__init__.py` docstrings that say something (0 tokens; better with deep mode)

Instead of `"""models package."""`:
```python
"""Data models: User and Item.

Modules: models (User, Item). Used by: shop.users, shop.items.
"""
```
Only the docstring is written: no imports or re-exports, which would run code on import and can cause cycles (the reason Velora dropped `from .x import *` earlier). Existing `__init__.py` files are never changed.

### 5.5 Data, notebook and model docs (0 tokens)

- **`data/README.md`, a data dictionary.** Per data file:
  - its size and row count, read only for small files (a cap, e.g. 50 MB)
  - columns with a sampled type (int, float, date, text) and the share of empty values, from the first 1,000 rows of CSV/TSV/Parquet headers
  - which scripts read or write it (from the data paths Velora already rewrites)
  - provenance placeholders ("Source: _fill in_", "License: _fill in_"), following the [Datasheets for Datasets](https://arxiv.org/abs/1803.09010) / [Hugging Face dataset card](https://huggingface.co/docs/datasets/dataset_card) structure
  - gitignored large data is listed with "not in the repository: download from _fill in_"
- **`notebooks/README.md`, a notebook index.** Each notebook with its title (the first markdown heading), the local modules and data files it uses, and suggested order (numbered prefixes, or the data flow).
- **`models/README.md`, a model card skeleton.** Each model file with its size, the script that writes it, and the scripts that load it, plus [model card](https://huggingface.co/docs/hub/model-cards) headings to fill in (intended use, training data, metrics, limitations).
- **`CITATION.cff`** (Research profile): title, authors from git (with consent: names only, never emails), the date, and the repository URL when there's a remote.

## 6. How it fits the pipeline

```
Phase 3 today:  MissingFiles → generate_project_files → DocumentationAgent (1 AI call) → smoke tests
Phase 3 new:    MissingFiles → FactSheet (local) → generate_project_files → ReferenceDocs (local)
                → profile docs (data/notebooks/models/citation, local)
                → DocumentationAgent (1 call: prose) [+ 1 call in deep mode] → render README + ARCHITECTURE
                → docs checks → smoke tests
```

- **`velora/facts/`:** one `FactSheet` per run (routes, CLI, config, public API, data files, notebooks, pipeline order), shared by every generator and both AI calls. Built once from the analysis Velora already does.
- **`velora/generate/docs/`:** templates per document, all pure functions of the `FactSheet` (like `generate/templates.py` today).
- **Docs checks** (new verification check `docs`):
  - commands in the README and `AGENTS.md` point at existing entry points or console scripts
  - relative links resolve
  - every public symbol appears in the reference
  - AI sentences only name things in the fact sheet

  Failures are reported like other verification problems.

## 7. Settings

| Setting | Default | |
|---|---|---|
| `velora.docs.depth` | `standard` | `standard`: facts + one short prose call. `deep`: plus the architecture/folder/module call (~+1–2.5k tokens) |
| `velora.generate.reference` | on | `docs/reference/` |
| `velora.generate.dataDocs` | on | `data/README.md`, `notebooks/README.md`, `models/README.md` |
| `velora.generate.projectDocs` | on | `CHANGELOG.md`, `CONTRIBUTING.md`, `CITATION.cff` (by profile) |
| `velora.generate.docsSite` | off | `mkdocs.yml` + mkdocstrings |

(All new keys extend the existing `velora.generate` object, so they appear as checkboxes.)

## 8. Measuring it

New columns in `velora eval`:
- **Docs facts covered:** the share of endpoints, CLI commands, env vars, entry points and public symbols that appear in the generated docs; target 100%, since they're extracted.
- **Docs checks passed:** commands real, links valid, no invented names; target 100%.
- **Tokens:** the standard mode must stay within today's targets; deep mode is reported separately.

The corpus already has the right cases: `fastapi_service` and `flask_api` (endpoints), `cli_tool` (CLI), `data_science`, `notebooks_heavy` and `ml_pipeline` (data, notebooks, models), `research_code` (citation), `flat_scripts` and `sibling_scripts` (student).

## 9. Steps

| Step | Delivers | Effort |
|---|---|---|
| G1 | `FactSheet`: routes (FastAPI/Flask/Django), CLI (argparse/click/typer), config + defaults, public API, pipeline order | 2–3 days |
| G2 | `docs/reference/` (modules, endpoints, cli, configuration) + `__init__.py` docstrings | 2 days |
| G3 | Profile-shaped README (sections 1–10), carry-over of the original README, run commands per framework | 2 days |
| G4 | Data dictionary, notebook index, model card, CITATION, CHANGELOG, CONTRIBUTING | 2 days |
| G5 | Deep mode: `DeepDocs` call, fact-checking of AI sentences, `ARCHITECTURE.md` | 1–2 days |
| G6 | Docs verification check, `velora eval` columns, settings in the extension, tests on the corpus | 1–2 days |

About 1.5–2 weeks in total. Each step is useful on its own; G1–G3 already fix everything in §1.

## 10. Already fixed while preparing this plan

- AI plans can no longer create **one-module packages** (the run above made `app/app.py`, `models/models.py`, …). Such folders are flattened into the package, and the review screen says so.
- The **placeholder `main.py`** ("Hello from your restructured project!") is no longer generated.

## Sources

- README conventions: [Real Python — Creating Great README Files](https://realpython.com/readme-python-project/), [freeCodeCamp — How to structure your README](https://www.freecodecamp.org/news/how-to-structure-your-readme-file/), [readme-best-practices](https://github.com/jehna/readme-best-practices)
- Documentation structure: [Diátaxis](https://diataxis.fr/), [Canonical — Diátaxis as a foundation](https://ubuntu.com/blog/diataxis-a-new-foundation-for-canonical-documentation)
- Data and model docs: [Datasheets for Datasets (Gebru et al.)](https://arxiv.org/abs/1803.09010), [Hugging Face — dataset cards](https://huggingface.co/docs/datasets/dataset_card), [Reusable templates for documenting datasets and models](https://arxiv.org/abs/2108.07374)
- `llms.txt` (considered, not adopted): [Ahrefs study — 97% of llms.txt files never read](https://www.ahrefs.com/blog/llmstxt-study/), [Rankability adoption report](https://www.rankability.com/data/llms-txt-adoption/). `AGENTS.md` already covers AI assistants in the repository.
