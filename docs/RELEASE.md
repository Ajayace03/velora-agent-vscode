# Releasing Velora

One tag publishes everything: the VS Code Marketplace, Open VSX (Cursor, Windsurf, Antigravity, Kiro, Trae, VSCodium), PyPI (`velora-agent`) and GitHub Releases. See [`.github/workflows/release.yml`](../.github/workflows/release.yml).

## One-time setup

1. **VS Code Marketplace (trusted publishing, no token):** on the [publisher management page](https://marketplace.visualstudio.com/manage), open the `cryptarchs` publisher → **Trusted Publishing** → **Create**: policy name `Velora release`, repository owner `Ajayace03`, repository `velora-agent-vscode`, workflow `release.yml`, environment `release`. The release job publishes with `vsce publish --oidc` (vsce 4.1+), so no `VSCE_PAT` secret is needed.
2. **Open VSX:** sign in at open-vsx.org with GitHub, sign the Eclipse publisher agreement, create an access token, and create the namespace once:
   ```bash
   npx ovsx create-namespace cryptarchs -p <token>
   ```
   Then [claim ownership of the namespace](https://github.com/eclipse/openvsx/wiki/Namespace-Access) so the extension shows as verified. Add the token as the repository secret `OVSX_PAT`.
3. **PyPI:** on pypi.org, add a *pending trusted publisher* for project `velora-agent`: owner `Ajayace03`, repository `velora-agent-vscode`, workflow `release.yml`, environment `release`. No token is stored.
4. **GitHub environment:** in the repository settings, create the environment `release` and add yourself as a required reviewer. The publish job waits for your approval.

## Each release

1. Make sure CI is green on `main` (all OS × Python jobs, both VS Code versions, the offline evaluation).
2. Run the evaluation with real models and pick the default (see below). Update `velora.model`'s default in `extension/package.json` and `DEFAULT_MODEL` in `core/src/velora/providers/gemini.py` if the result changes it.
3. Go through the manual checklist below in each editor.
4. Set the version in `extension/package.json`, `core/pyproject.toml` and `core/src/velora/__init__.py`, and change `## [x.y.z] - Unreleased` in `extension/CHANGELOG.md` to today's date.
5. Commit, then tag and push:
   ```bash
   git tag v2.0.0
   git push origin v2.0.0
   ```
   The release workflow checks that all versions match the tag and the changelog has the section, runs the core tests, builds the `.vsix`, wheel and sdist with checksums, then waits for approval before publishing.

## Choosing the default model

```bash
export GOOGLE_API_KEY=...
PYTHONPATH=core/src python -m velora eval --corpus corpus --out eval-report \
    --model offline --model gemini:gemini-4-hydrogen --model gemini:gemini-3.5-flash-lite --model gemini:gemini-3.8-flash
```

`eval-report/report.md` lists each model's rates, token median / p95 and the time for the generated 700-file repository against the targets, and names the recommended model: the best success rate among models that meet every target, then the fewest tokens. Local models work too: `--model openai:qwen3-coder@http://localhost:11434/v1`.

Targets: ≥ 95% of runs with no new unresolved imports · ≥ 90% of projects with tests still passing · ≤ 3,000 median and ≤ 6,000 p95 tokens · ≤ 2 minutes for 700 files.

## Manual checklist (per editor)

Run in **VS Code**, **Cursor** and **Windsurf** (and Antigravity if available), with the `.vsix` from the release build installed and a copy of a corpus project open (e.g. `corpus/data_science`).

| # | Check | VS Code | Cursor | Windsurf |
|---|---|---|---|---|
| 1 | The extension installs (Open VSX for forks) and **Velora: Start Project Refactoring** opens the panel | ☐ | ☐ | ☐ |
| 2 | First run creates the Python environment, with progress, and a second run reuses it | ☐ | ☐ | ☐ |
| 3 | Offline: plan → review (edit one destination, keep one file in place) → apply in copy mode | ☐ | ☐ | ☐ |
| 4 | The result screen shows verification passed, health before → after and the generated files | ☐ | ☐ | ☐ |
| 5 | **Review changes** opens a diff; clicking a verification problem (break a file, then **Verify the Last Run Again**) opens it at the line | ☐ | ☐ | ☐ |
| 6 | **Undo** removes `structured_project` | ☐ | ☐ | ☐ |
| 7 | Git-branch mode in a clean repository: one commit on `velora/restructure-…`, history shows renames, **Undo** returns to the original branch | ☐ | ☐ | ☐ |
| 8 | Gemini: set the key, run once, tokens reported and within budget | ☐ | ☐ | ☐ |
| 9 | `openaiCompatible` with a local Ollama model works | ☐ | ☐ | ☐ |
| 10 | `editor` provider with Copilot (VS Code only; elsewhere a clear message) | ☐ | n/a | n/a |
| 11 | **Set Up MCP Server for AI Agents**: the agent lists Velora's 8 tools (Cursor: if it shows "0 tools", add the shown `mcp.json` entry by hand and note it) | ☐ | ☐ | ☐ |
| 12 | Ask the agent "restructure this project with Velora": analyze → plan → apply → verified, 0 Velora tokens | ☐ | ☐ | ☐ |
| 13 | Settings from 1.x are migrated; the old command IDs still work | ☐ | ☐ | ☐ |
| 15 | On the git-mode result, add a root `helper.py` and a root `test_x.py`: **Place New Files (Sync)** lists both, applying makes one commit on `velora/sync-…`, **Undo** returns to the restructure branch | ☐ | ☐ | ☐ |
| 16 | Add a function, then **Update Docs from the Code**: it appears in `docs/reference/`, a hand-written `docs/notes.md` is untouched, **Undo** restores the old docs | ☐ | ☐ | ☐ |
| 17 | The status bar shows a spinner while running and the health score after; the walkthrough opens once on a fresh install (*Velora: Get Started* reopens it) | ☐ | ☐ | ☐ |
| 18 | `velora.defaultMode` = `git` preselects the git-branch option in a clean repository and falls back to copy otherwise | ☐ | ☐ | ☐ |
| 14 | Light and dark themes are readable; keyboard-only use of the form and review screen works | ☐ | ☐ | ☐ |

Record failures as issues before tagging.
