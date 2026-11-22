# Change Log

All notable changes to the "velora" extension will be documented in this file.

Check [Keep a Changelog](http://keepachangelog.com/) for recommendations on how to structure this file.

## [1.2.0] - Unreleased

### Fixed
- Import rewriting now works: relative imports were never rewritten because of a path bug, and absolute imports between project modules (`import utils`, `from helpers import x`) are now rewritten too, including renamed files
- The agent crashed on Python 3.8–3.11 (backslash inside an f-string in Phase 1)
- The AI's file plan is validated before anything moves: no writes outside the output folder, files the AI left out are kept, invented files are ignored, duplicate destinations are resolved
- `requirements.txt` generation: pipreqs is now found (it was looked up on PATH), and the pip-chill fallback, which listed the agent's own packages, is replaced by the project's original file
- Requirements cleanup no longer drops packages whose names contain "debug" or "testlib"
- The success message is no longer shown when the agent fails
- Python not being installed now shows a clear message instead of an unhandled error
- Progress lines split across output chunks are parsed correctly

### Changed
- The Google API key is stored in VS Code's secure storage; the old setting is migrated automatically. New command: **Velora: Set Google API Key**
- Velora's intermediate files are kept in extension storage instead of the user's project, and venvs, caches, `node_modules` and earlier output are no longer scanned or copied
- Running the project's entry points during smoke tests is now opt-in (`runEntryPoints` setting)
- Velora only replaces a `structured_project` folder it created itself, and asks first
- Generated `__init__.py` files no longer use `from .module import *`
- An existing README is kept as `README.original.md`
- Git remote URLs are stripped of embedded credentials and no longer sent to the AI; the code summary sent to the AI is capped in size
- The agent's Python environment lives in extension storage and packages are only reinstalled when requirements change
- Redesigned form: follows the VS Code theme, has a Content-Security-Policy, uses placeholders instead of prefilled answers and remembers your last answers
- Only one Velora panel and one run at a time; multi-root workspaces ask which folder to use
- New settings: `model`, `runEntryPoints`; `pythonPath` now auto-detects Python when empty
- Extension requires a trusted workspace
- Minimum Python is now 3.11, the oldest version still receiving security updates (3.9 and 3.10 are end-of-life). The agent uses modern type hints and the built-in `tomllib`, so `pyproject.toml` dependencies (standard `[project]` and Poetry) are now read properly
- Agent phase files renamed (`phase1_discovery.py`, `phase2_restructure.py`, `phase3_documentation.py`) with shared code in `common.py`
- Smaller package: compressed icon, no Python caches or dev files in the .vsix

### Added
- Unit tests for the agent (import rewriting, plan validation, end-to-end Phase 2) and extension activation tests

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