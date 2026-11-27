# Velora 2.0 test plan

Everything Velora does, how each part is tested today, and what still needs testing:
the edge cases, every mode and provider, failure and recovery, security, performance and
the platform matrix. Use it before tagging 2.0 and after any big change.

**Legend:** ✅ automated today (file named) · ➕ to automate (gap) · 👤 manual · **P1** must pass
before release · **P2** should pass · **P3** nice to have

---

## 1. Where things stand (27 November 2026)

| Suite | Tests | Runs on | How to run |
|---|---|---|---|
| Core (`core/tests`, 27 files) | 303 (3 of them opt-in stress tests: VELORA_STRESS=1) | Python 3.12, 3.13 (3.14 earlier) | `python -m unittest discover -s tests` in `core/` |
| Extension (`extension/src/test`) | 26 (8 need `VELORA_TEST_PYTHON`) | VS Code stable and 1.85 | `npx vscode-test` in `extension/` |
| Evaluation (`velora eval`) | 15 corpus projects + 700-file synthetic | offline only so far | `velora eval --corpus ../corpus --model offline` |
| Manual checklist | 18 rows | not run yet | [RELEASE.md](RELEASE.md) |

### Findings from preparing this plan

| ID | Finding | Status |
|---|---|---|
| **F1** | Rewritten files changed line endings: on Windows a file with LF endings was written back with CRLF; on Linux and macOS a CRLF file became LF, so git showed the whole file as changed. A UTF-8 byte-order mark was dropped, and a file with one counted as rewritten even when nothing changed. | **Fixed** (27 Nov): user files are read and written as exact bytes in the rewrite, repair and sync steps. ✅ test_line_endings (7 tests, incl. a git-mode commit) |
| **F2** | Git mode commits with the user's git config, so the project's own `pre-commit` hooks run, and `commit.gpgsign` may ask for a passphrase. | **Decided** (27 Nov): hooks keep running; a rejecting hook rolls the run back with a message naming the hook and quoting it; a commit still waiting after 120 s (a passphrase prompt nobody sees) is stopped and rolled back. ✅ D-14, D-15 |
| **F3** | Update Docs refreshed any file that carried Velora's mark, even after you edited it. Also: a README you wrote after the restructure was overwritten when `README.original.md` already existed. | **Decided and fixed** (27 Nov): every doc Velora refreshes ends with a fingerprint of its own text (an invisible HTML comment); an edited doc is kept and listed. A README not written by Velora is never replaced. ✅ I-09 |
| **F6** | The stress test (A-11) hung for over 20 minutes: one 20 MB generated module made the docs check quadratic (one search of the reference per name), was parsed by the rewrite although it had no imports, and was parsed and walked about 9 times per run (peak 3.4 GB). | **Fixed** (27 Nov): linear docs check; files with nothing to rewrite are not parsed; big files parsed once per run; modules over 1 MB (generated code) are read from their import lines and top-level definitions only and left out of the API reference. 20 MB module: over 20 min → 2 s, 88 MB. ✅ StressTests, PerformanceGuardTests |
| **F5** | Automating the P2 cases (27 Nov) found and fixed: undoing an older run deleted a newer run's output (two copy runs share `structured_project/`); two runs at once on the same project collided and both failed; files inside a nested git repository (vendored code) were moved out of it; `%run x.py` and `!python x.py` in notebooks were not updated; a damaged plan file gave a raw JSON error; a failed phase said only "see the output above". Decided: an in-place sync can't be undone over later edits (Undo names the files). | **Fixed**, each with a test |
| **F4** | Automating the P1 cases (27 Nov) found and fixed: links and Windows junctions were followed out of the project (in git mode Velora would have moved files out of the linked folder); case-only renames (`Utils.py` → `utils.py`) were silently dropped; files with a PEP 263 coding comment (e.g. Latin-1) were left unrewritten so their imports broke silently; `__import__('x')` was not rewritten and computed imports and `sys.path` changes were not reported; the CLI crashed on a cp1252 console; an empty project failed with "Planning failed"; a missing project folder was reported as a discovery failure. | **Fixed**, each with a test |

---

## 2. Test environments

| Dimension | Values | Priority |
|---|---|---|
| OS | Windows 11 (incl. a path with spaces), Ubuntu 24.04, macOS 15 (Apple silicon) | P1: all three |
| Python running Velora | 3.11 (minimum), 3.12, 3.13, 3.14 | P1: 3.11 and 3.13; P2: the rest |
| Python of the user's project | same as above, plus a project needing 3.9 (`.venv` with 3.9) | P2 |
| Editor | VS Code stable, VS Code 1.85 (minimum), Insiders, Cursor, Windsurf, VSCodium, Antigravity | P1: stable, 1.85, Cursor; P2: others |
| Remote | WSL, SSH remote, Dev Container, Codespaces | P2 |
| Provider | offline, Gemini (default model), OpenAI-compatible (Ollama locally, OpenAI), editor (Copilot), MCP host-agent (Copilot agent, Cursor, Claude Code) | P1: offline, Gemini, editor, MCP; P2: Ollama |
| Git | none, clean repo, dirty repo, monorepo subfolder, detached HEAD, no commits yet, LFS, submodule, `core.autocrlf=true` | P1: first three |

## 3. Test projects

**Existing:** the 15 corpus projects (`corpus/projects.toml`) and the synthetic 700-file project
from `velora eval`.

**Edge-case projects**, built by the tests themselves (unicode names, undecodable bytes and links can't be
committed reliably). ✅ = covered by `test_edge_cases.py` / `test_git_edges.py`; the rest are P2/P3:

| Project | What it contains |
|---|---|
| ✅ `empty` | no files; then only a README; then only notebooks |
| ✅ `unicode_names` | `données.py`, `模型.py`, a folder with spaces, an emoji in a data file name |
| ✅ `encodings` | a Latin-1 source file, a UTF-8 file with BOM, a file with CRLF, one with mixed endings |
| ✅ `shadowing` | modules named `logging.py`, `random.py`, `requests.py`, `test.py`, `src.py` |
| ✅ `case_clash` | `Utils.py` and `utils/` (Windows and macOS are case-insensitive) |
| ✅ `dynamic_imports` | `importlib.import_module(f"plugins.{name}")`, `__import__`, `sys.path.insert`, `try: import x except ImportError` |
| ✅ `star_and_type` | `from x import *`, `__all__`, `if TYPE_CHECKING:` imports, `from . import *` |
| ✅ `namespace_pkgs` | packages without `__init__.py`, a `__main__.py`, a nested `src/` that is not a layout |
| ✅ `deep_relative` | `from ....a import b`, relative imports beyond the top package |
| ✅ `syntax_errors` | one file that doesn't parse, one Python 2 file |
| `huge_files` | a 1 GB data file (git-ignored and not), a 20 MB `.py` (generated), a 50 MB notebook |
| ✅ `links` | a symlink to a file, a symlink to a folder outside the project, a Windows junction |
| ✅ `locked_readonly` | a read-only file; a file kept open by another process (Windows) |
| ✅ `monorepo` | the project is `services/api/` inside a bigger git repository |
| `conflicting_output` | already has a `structured_project/` folder the user made |
| `nested_projects` | a project inside the project (its own `pyproject.toml` and `.git`) |
| `already_clean` | a perfect src layout: the plan should move nothing |

---

## 4. Test cases by feature

### A. Analyze and plan

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| A-01 | Plan each corpus project offline | Every file is placed once; no AI call; nothing is written to the project | ✅ test_corpus, test_analysis | P1 |
| A-02 | Plan with Gemini | One compact call at most; prompt has no file contents; tokens ≤ estimate | ✅ test_ai_planner (fake model) · 👤 real Gemini | P1 |
| A-03 | AI answer invalid, partial, invents files, uses keywords, clashes file/folder | Falls back to the offline rules for the bad parts; notes explain | ✅ test_ai_planner, test_rewrite | P1 |
| A-04 | Budget smaller than the call | Call skipped and recorded; offline plan used | ✅ test_ai_planner | P1 |
| A-05 | `.gitignore` (nested, negations), venvs, `node_modules`, caches | Skipped and counted | ✅ test_analysis | P1 |
| A-06 | Each persona on the same project | Layout matches the persona file | ✅ test_analysis, test_corpus | P1 |
| A-07 | Frameworks: Django stays in place, Flask templates move with the app, FastAPI, Streamlit | As listed | ✅ test_corpus | P1 |
| A-08 | `empty`, `syntax_errors`, `namespace_pkgs`, `already_clean` | Clear message or a plan that moves nothing; no crash | ✅ test_edge_cases | P1 |
| A-09 | `unicode_names`, `case_clash`, `shadowing` | Valid, importable destinations; no two files on the same case-insensitive path; no module named after stdlib in a new place | ✅ test_edge_cases | P1 |
| A-10 | 700 files offline / with AI | Under 60 s offline; prompt stays small | ✅ test_evaluation, test_ai_planner | P1 |
| A-11 | 5,000 files, 20 MB source file | Finishes; memory under 1 GB | ✅ test_more_edges (opt-in: VELORA_STRESS=1) | P2 |
| A-12 | Health score before/after with reasons | Deductions explain every lost point | ✅ test_analysis | P2 |
| A-13 | Estimate (`velora estimate`) | Matches what is sent within 10% | ✅ test_ai_planner, test_cli | P2 |

### B. Review and edit the plan (panel)

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| B-01 | Change a destination, keep a file in place, apply | Applied as edited; imports follow | ✅ test_workflow, test_rpc · 👤 panel | P1 |
| B-02 | Edited path outside the project (`../x.py`, `C:\x.py`), empty, duplicate, file→folder clash, keyword folder | Refused or fixed with a note, before anything moves | ✅ test_pipeline, test_workflow | P1 |
| B-03 | 500-move plan in the panel | Scrolls, stays responsive, filters | 👤 | P2 |
| B-04 | Keyboard only; screen reader labels; light/dark/high contrast | Usable and readable | 👤 | P2 |
| B-05 | Close the panel mid-plan, reopen | One panel; state consistent; no second run | 👤 | P2 |

### C. Apply in copy mode

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| C-01 | Every corpus project | `structured_project/` complete; original untouched (byte-for-byte) | ✅ test_corpus, test_workflow | P1 |
| C-02 | Run twice | Second run replaces Velora's own output only after asking | ✅ test_pipeline · 👤 prompt | P1 |
| C-03 | `structured_project/` exists and is not Velora's | Refused, nothing deleted | ✅ test_pipeline | P1 |
| C-04 | Failure half-way (exception injected, disk full) | Output folder removed; run marked failed | ✅ test_workflow (exception), test_edge_cases (disk full) | P1 |
| C-05 | Cancel from the notification mid-apply | Stops; output removed; panel usable | 👤 | P1 |
| C-06 | `huge_files`, `links`, `locked_readonly` | Big ignored files not copied; symlinks not followed outside the project; clear errors for locked files | ✅ test_more_edges (1 GB ignored file), test_edge_cases (links), test_git_edges (locked) | P2 |

### D. Apply in git-branch mode

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| D-01 | Every corpus project | One commit on `velora/restructure-…`; moves recorded as renames | ✅ test_workflow | P1 |
| D-02 | Dirty tree, untracked files, staged changes, not a repo | Refused with the reason; panel offers copy only | ✅ test_workflow · 👤 panel | P1 |
| D-03 | Failure half-way | Back on the original branch; Velora's branch deleted; tree clean | ✅ test_workflow | P1 |
| D-04 | Process killed mid-run (close VS Code) | Next undo recovers the branch and the original state | ✅ test_workflow (interrupted run) · 👤 real kill | P1 |
| D-05 | Undo after the branch was merged | Refused with "revert it there" | ✅ test_workflow | P1 |
| D-06 | Detached HEAD, repo with no commits | Refused with the reason | ✅ test_more_edges | P2 |
| D-07 | `monorepo` (project is a subfolder) | Only the subfolder changes; status check limited to it | ✅ test_git_edges | P1 |
| D-08 | Branch name already exists | New unique name or a clear error | ✅ test_more_edges | P2 |
| D-09 | LFS-tracked data, submodule inside the project | LFS pointers move intact; submodule left alone | ✅ test_more_edges (nested repository left alone) · 👤 LFS | P3 |
| D-10 | Line endings in the git-mode commit (F1); also with `core.autocrlf=true` on Windows | Only rewritten lines change | ✅ test_line_endings, test_git_edges (autocrlf true) | P1 |
| D-11 | Case-only rename (`Utils.py` → `utils.py`) on Windows/macOS | Rename recorded, file not lost | ✅ test_git_edges | P1 |
| D-12 | File open and unsaved in the editor during apply | Editor shows the move; no data loss | 👤 | P2 |
| D-13 | Runtime checks (tests, import smoke) in git mode | The commit contains no files they wrote | ✅ test_verify | P1 |
| D-14 | Repo with a failing `pre-commit` hook | Run rolls back with a message naming the hook (F2) | ✅ test_git_edges (current behaviour: hooks run; a failing hook rolls back with its message) | P1 |
| D-15 | `commit.gpgsign=true` without an agent | Doesn't hang: times out or explains (F2) | ✅ test_more_edges (a signer that never answers is stopped after the timeout) | P2 |

### E. Rewriting imports, paths, notebooks, configs

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| E-01 | Absolute, relative, submodule, renamed module, `import a.b` without alias and its uses | All rewritten; external imports untouched | ✅ test_pipeline, test_rewrite | P1 |
| E-02 | `mock.patch("x.y")`, `patch.dict`, `import_module`, `reload`, `find_spec` strings | Rewritten | ✅ test_rewrite | P1 |
| E-03 | Data paths in code and notebooks, quote style kept | Rewritten to the new data location | ✅ test_rewrite | P1 |
| E-04 | `setup.py`/`pyproject` entry points, `python -m` in configs and CI | Rewritten | ✅ test_rewrite | P1 |
| E-05 | `dynamic_imports`, `star_and_type`, `deep_relative` | Static ones rewritten; dynamic ones reported in the result, not silently broken | ✅ test_edge_cases | P1 |
| E-06 | `encodings`: Latin-1, BOM, CRLF, mixed | Line endings and BOM preserved (F1); a non-UTF-8 file left unchanged with a warning | ✅ test_line_endings, test_edge_cases (Latin-1 declared, undecodable) | P1 |
| E-07 | Notebook with broken JSON, outputs, magics (`%run`, `!python x.py`) | Bad cells skipped; `%run` paths rewritten or reported | ✅ test_rewrite, test_more_edges (`%run` and `!python` paths follow the move) | P2 |
| E-08 | Comments and docstrings mentioning module names | Left alone (no false rewrites) | ✅ test_more_edges | P2 |

### F. Verify and repair

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| F-01 | Only new problems count; moved files still match | Passes | ✅ test_verify | P1 |
| F-02 | Syntax, imports, names, ruff, pyright (installed / missing), docs check | Each reported before/after/new | ✅ test_verify, test_docscheck | P1 |
| F-03 | Import smoke and pytest on a scratch copy, timeout, project Python found | As listed; nothing written to the project | ✅ test_verify, test_security | P1 |
| F-04 | Local repair, one-module repair, AI choice between candidates, AI answer outside candidates | Passes | ✅ test_verify | P1 |
| F-05 | Repair makes things worse | Repairs undone, noted | ✅ test_verify | P1 |
| F-06 | `existing_errors` (problems before the restructure) | Not counted as new | ✅ test_corpus | P1 |
| F-07 | Project tests that need a database or network | Reported as failing before and after → not new | 👤 | P2 |
| F-08 | Tests that write files or change the working directory | Only the scratch copy changes | ✅ test_security, test_release_checks, test_more_edges | P2 |
| F-09 | Verify again after the user edits the result; after switching branch | Re-checks; asks to switch to the branch | ✅ test_rpc, test_more_edges | P2 |
| F-10 | Real-model repair choice (Gemini, Copilot) | Picks a candidate; tokens small | 👤 | P2 |

### G. Generated project files

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| G-01 | pyproject, import contract, CI, pre-commit, `.env.example`, AGENTS.md, MIGRATION.md, smoke test | Created when missing, never overwritten; options turn each off | ✅ test_generate | P1 |
| G-02 | Generated projects pass their own CI (ruff, lint-imports, pytest) | Passes | ✅ test_generate (locally) · 👤 push one to GitHub and watch Actions | P1 |
| G-03 | Dependencies from imports, notebooks, versions from `.venv` | Passes | ✅ test_generate | P1 |
| G-04 | `pip install -e .` works on the result for each layout | Passes | ✅ test_release_checks (wheel built and installed for 3 layouts) | P1 |
| G-05 | Project already packaged with `setup.py`/Poetry | pyproject skipped with the reason | ✅ test_generate, test_pipeline | P2 |

### H. Docs (README, reference, data docs, deep docs, docs check)

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| H-01 | README per profile (web, CLI, data, library, research, student) | Real commands, endpoints, settings; user README kept as `README.original.md` | ✅ test_readme | P1 |
| H-02 | API reference: every public name, links resolve | Passes | ✅ test_reference, test_docscheck | P1 |
| H-03 | Data dictionary never copies values; notebook index; model card | Passes | ✅ test_datadocs | P1 |
| H-04 | Deep docs: invented names removed; offline skips | Passes | ✅ test_deepdocs (fake model) · 👤 Gemini and Copilot | P1 |
| H-05 | Docs check: wrong commands, broken links, missing names are warnings | Passes | ✅ test_docscheck | P1 |
| H-06 | AI prose quality on 5 real projects | Accurate, no invented features (review by hand) | 👤 | P2 |
| H-07 | Docs for `unicode_names`, a project with 300 modules | Readable; reference split sensibly | ✅ test_more_edges | P3 |

### I. Update Docs (`velora docs`)

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| I-01 | First update on a project; user README | Docs written; README kept as `README.original.md` | ✅ test_docs_update | P1 |
| I-02 | Code changed → update | Reference shows the new names; user docs untouched | ✅ test_docs_update | P1 |
| I-03 | No changes → update | Nothing written, no run recorded | ✅ test_docs_update | P1 |
| I-04 | Undo; undo after editing a doc | Restored; edited file left alone | ✅ test_docs_update | P1 |
| I-05 | With Gemini / Copilot / host-agent prose | One call / zero Velora tokens with host prose | ✅ test_docs_update, test_mcp · 👤 real models | P1 |
| I-06 | On the copy-mode result; on the original project; on a project Velora never touched | Folder picker offers both; works on all three | ✅ test_rpc · 👤 picker | P1 |
| I-07 | Hand-written page inside `docs/reference/` | Whole reference folder kept (by design) | ✅ test_more_edges | P2 |
| I-08 | Deep depth via update | `docs/ARCHITECTURE.md` written and fact-checked | ✅ test_more_edges | P2 |
| I-09 | You edited Velora's README, then update | Decide the behaviour (**F3**) and test it | ✅ test_release_checks (current behaviour: refreshed, Undo restores your edit) | P1 |
| I-10 | Folder with no Python files; missing folder | Clear error, nothing written | ✅ test_docs_update, test_more_edges | P2 |

### J. Sync (`velora sync`)

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| J-01 | New root module, test, script, data file after a git-mode restructure | Placed by persona; imports rewritten | ✅ test_sync | P1 |
| J-02 | Dry run | Nothing changes | ✅ test_sync | P1 |
| J-03 | Git mode, in place, edited placements, bad placements | Passes | ✅ test_sync | P1 |
| J-04 | Destination exists | File left with the reason | ✅ test_sync | P1 |
| J-05 | Never restructured | Note, nothing moves | ✅ test_sync | P1 |
| J-06 | Copy-mode result (history from `_refactor_report`) | Passes | ✅ test_rpc | P1 |
| J-07 | Second sync after the first | Synced files are known; nothing to place | ✅ test_sync | P1 |
| J-08 | New package at the root; new module in an unknown folder; new notebook | Package under `src/`; module placed; notebook to `notebooks/` | ✅ test_sync | P1 |
| J-09 | A new module that the existing code imports (`from helpers import x` in old code) | The old code's import is rewritten too | ✅ test_sync | P1 |
| J-10 | A data file the code opens by path | The path in code is rewritten | ✅ test_sync | P1 |
| J-11 | Git-ignored new files; files the user moved by hand since the restructure | Ignored files stay; hand-moved files are not "new" if inside the layout | ✅ test_more_edges | P2 |
| J-12 | Undo after the user changed a synced file | Decide: keep the user's change or refuse | ✅ test_more_edges (decided: undo refuses and names the changed files) | P2 |
| J-13 | Verification fails after sync | Run kept with warnings; Undo offered | ✅ test_more_edges | P2 |
| J-14 | Django project (code root empty) | Python files never moved | ✅ test_more_edges | P2 |

### K. Undo and history

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| K-01 | Undo each run type: copy, git, docs, sync (git and in place) | Exact previous state | ✅ test_workflow, test_docs_update, test_sync | P1 |
| K-02 | Several runs, undo repeatedly | Undoes newest first; history statuses correct | ✅ test_rpc, test_sync (git → sync → docs, undone newest first) | P1 |
| K-03 | Undo by run ID out of order | Allowed only when safe, else a clear refusal | ✅ test_more_edges (decided: only the newest run on a folder can be undone) | P2 |
| K-04 | `runs.json` corrupt or missing | History empty, no crash | ✅ test_more_edges | P2 |
| K-05 | Work folder deleted (temp cleaned) | Undo explains it can't; copy output still removable by hand | ✅ test_more_edges | P3 |

### L. Providers and token budget

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| L-01 | Gemini: retries on 429/503, gives up cleanly, friendly errors (bad key, quota, unknown model) | Passes | ✅ test_providers · 👤 real errors | P1 |
| L-02 | OpenAI-compatible: structured output, server without `json_schema`, retries | Passes | ✅ test_mcp (OpenAICompatibleTests) · 👤 Ollama, OpenAI | P1 |
| L-03 | Editor models: Copilot answers; user declines consent; no models offered | Passes | ✅ test_mcp (EditorProviderTests) · 👤 consent dialog | P1 |
| L-04 | Offline needs no key anywhere | Passes | ✅ test_cli, extension tests | P1 |
| L-05 | Budget respected per run across steps | Passes | ✅ test_ai_planner, test_verify | P1 |
| L-06 | `velora eval` with Gemini models | All targets met; default model chosen | 👤 | P1 |
| L-07 | Network drops mid-call | Falls back or fails cleanly; no half-applied run | ✅ test_more_edges, test_edge_cases | P2 |

### M. MCP server

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| M-01 | Protocol versions, `server/discover` fallback, tools list, errors | Passes | ✅ test_mcp | P1 |
| M-02 | Analyze → plan → apply → verify → undo with zero Velora tokens | Passes | ✅ test_mcp | P1 |
| M-03 | Sync dry run and Update Docs with host prose | Passes | ✅ test_mcp | P1 |
| M-04 | Official MCP SDK client | Passes | ✅ test_mcp | P1 |
| M-05 | Copilot agent, Cursor, Claude Code: the 8 tools show and a full run works | Passes | 👤 | P1 |
| M-06 | Agent sends a relative path, wrong types, a huge mapping | Tool error the agent can fix | ✅ test_more_edges | P2 |
| M-07 | Two tool calls at once on the same project | Second refused or queued; no corruption | ✅ test_more_edges (decided: a lock per project; the second call is refused) | P2 |

### N. Command line

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| N-01 | Every command's `--help`; `version` | Passes | ✅ test_more_edges (every command) | P2 |
| N-02 | Exit codes: 0, 1, 2–5 (verify failed = 5) | Passes | ✅ test_release_checks (0, 1, 2, 3, 4, 5) | P1 |
| N-03 | `run --mode git`, `apply --mapping-file`, `docs`, `sync --dry-run`, `undo`, `history`, `facts`, `eval` | Passes | ✅ test_more_edges (plan → apply --mapping-file → history → verify → docs → sync → facts → undo) | P2 |
| N-04 | Non-UTF-8 Windows console (cp1252) | No `UnicodeEncodeError` (seen when testing M8 without `PYTHONIOENCODING`) | ✅ test_release_checks | P1 |
| N-05 | Used in CI (GitHub Actions): `velora run --offline` then `velora verify` | Works without a terminal; exit code decides the job | 👤 | P2 |

### O. Extension UI

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| O-01 | Commands registered (incl. 1.x IDs); one panel | Passes | ✅ extension tests | P1 |
| O-02 | First run builds Velora's Python environment with progress; second run reuses it | Passes | 👤 | P1 |
| O-03 | No Python, Python 3.10 only, no internet for `pip` | Clear message each time | 👤 | P1 |
| O-04 | Untrusted workspace; multi-root workspace | Refused / asks which folder | 👤 | P1 |
| O-05 | Result screen: verification, health, generated files, click a problem → opens at the line | Passes | 👤 | P1 |
| O-06 | Review changes diffs; Undo from notification | Passes | 👤 | P1 |
| O-07 | Update Docs and Sync commands: checklist, untick, notifications, Undo | Passes | 👤 | P1 |
| O-08 | Status bar: spinner, result, tokens, `velora.statusBar` off | Passes | 👤 | P2 |
| O-09 | Walkthrough opens once; steps and links work | Passes | ✅ pages packaged · 👤 | P2 |
| O-10 | `velora.defaultMode` = git preselects git; falls back to copy | Passes | ✅ setting read · 👤 panel | P2 |
| O-11 | Settings migration from 1.x | Passes | ✅ extension tests | P1 |
| O-12 | Remote: WSL, SSH, Dev Container | Core runs on the remote side; paths correct | 👤 | P2 |

### P. Security and privacy

| ID | Case | Expected | Status | P |
|---|---|---|---|---|
| P-01 | API keys never reach the project's code (import smoke, pytest, entry points) | Passes | ✅ test_security | P1 |
| P-02 | No file contents in any prompt; data values never in docs | Passes | ✅ test_ai_planner, test_deepdocs, test_datadocs | P1 |
| P-03 | Git remote credentials stripped | Passes | ✅ test_pipeline | P1 |
| P-04 | Edited mappings and placements can't write outside the project | Passes | ✅ test_pipeline, test_sync | P1 |
| P-05 | Code-running checks are opt-in and run on scratch copies | Passes | ✅ test_verify, test_security | P1 |
| P-06 | Malicious project: a test that deletes `..`, a `conftest.py` that reads env vars, a path-traversal file name | Only the scratch copy is at risk; no secrets visible | ✅ test_release_checks | P1 |
| P-07 | Symlink pointing outside the project | Not followed or copied | ✅ test_edge_cases (junction on Windows; symlinks where allowed) | P1 |
| P-08 | Webview CSP; messages from the webview validated | Passes | ✅ partial (parse functions) · 👤 CSP | P2 |
| P-09 | Dependency audit of the core and extension (`pip-audit`, `npm audit`) | No known high-severity issues | 👤 | P2 |

### Q. Performance

| Measure | Target | Status |
|---|---|---|
| 700-file project, offline, full run | ≤ 60 s (30 s measured, 27 Nov) | ✅ test_evaluation |
| 5,000-file project, offline | ≤ 5 min, ≤ 1 GB memory | ✅ opt-in StressTests (131 s) |
| 20 MB generated module | ≤ 5 min, ≤ 1 GB memory | ✅ opt-in StressTests (2 s, 88 MB) |
| Tokens per AI run (median) | ≤ 3k (deep docs +1–2.5k) | ✅ fake model · 👤 real |
| First-run environment setup | ≤ 2 min on broadband | 👤 |
| Sync on a 700-file project | ≤ 30 s | ✅ opt-in StressTests (6 s) |

### R. Robustness and fault injection

| ID | Case | Expected | P |
|---|---|---|---|
| R-01 | Kill the core process mid-apply (copy and git) | Next start: undo recovers; no half output left visible. ✅ test_git_edges (process killed mid-run, copy and git; undo restores) | P1 |
| R-02 | Disk full during copy | Output removed; clear message. ✅ test_edge_cases (disk full half-way) | P2 |
| R-03 | Permission denied on one file | Run fails cleanly or skips with a warning, never half-applied. ✅ test_git_edges | P1 |
| R-04 | File changes while Velora runs (user saves) | Detected, or the run is safe to undo | P2 |
| R-05 | Two Velora runs on the same project (two windows) | Second refused. ✅ test_more_edges (project lock) | P2 |
| R-06 | Another program holds a file during git mode (an editor, antivirus, a sync tool) | No crash; the run rolls back with a clear error. ✅ test_git_edges (file held open, Windows) | P1 (Windows) |
| R-07 | Very long paths (> 260 characters) on Windows | Works or explains. ✅ test_more_edges (Windows: works, or fails with the reason and no output left) | P2 |
| R-08 | Core crashes with a Python traceback | Extension shows a short message; log has details. ✅ test_edge_cases (one-line RPC error, traceback in the log) | P1 |
| R-09 | Corrupt plan file in the work folder | "unknown plan" error, no crash. ✅ test_more_edges | P2 |
| R-10 | Cancel during environment setup | Setup can be resumed next time | P2 |
| R-11 | Network off during a Gemini run | Friendly error; offline still works. ✅ test_edge_cases (every model call fails: offline plan and template docs) | P1 |
| R-12 | Line endings and BOM preserved through rewrite, sync, repair | Fixed (F1); ✅ test_line_endings | P1 |

---

## 5. How to run it

**Every change (automated, ~5 min):**

```bash
cd core && python -m unittest discover -s tests              # 303 tests (3 stress tests run with VELORA_STRESS=1)
cd extension && VELORA_TEST_PYTHON=<python with core deps> npx vscode-test   # 26 tests
velora eval --corpus corpus --model offline --out eval-out   # all targets met
```

**Before release (in this order):**

1. ~~Decide F2 and F3~~ (done 27 Nov; F1 fixed).
2. ~~Automate the ➕ P1 cases~~ (done 27 Nov: edge-case projects are built by the tests in `test_edge_cases.py`, `test_git_edges.py`, `test_release_checks.py`).
3. Green CI on Windows, Ubuntu and macOS with Python 3.11 and 3.13.
4. `velora eval` with Gemini (and Ollama if available); pick the default model.
5. The 👤 P1 cases in VS Code, then the manual checklist in [RELEASE.md](RELEASE.md) in VS Code, Cursor and Windsurf.
6. Robustness R-01, R-03, R-06, R-08, R-11 by hand on Windows.

**Exit criteria for 2.0:** every P1 passes; no open P1 bug; P2 failures have an issue
and a workaround in the README; eval targets met with the default model.

## 6. Reporting a failure

Record: the case ID, OS, editor and version, Python, provider and model, mode, the project
(corpus name or a minimal copy), what happened versus what was expected, and the
**Velora AI Agent** output log (or the CLI output). Attach `runs.json` and the run folder
from the work folder for apply, sync and undo problems.
