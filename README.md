# Velora

![Velora AI Agent](extension/images/banner_velora.png)

**Velora restructures messy Python projects into clean, documented ones — safely, with proof the result still works.** It runs as an editor extension (VS Code, Cursor, Windsurf, Antigravity, VSCodium) and as a command-line tool.

[![Velora 2.0 launch film: watch the 1-minute video](docs/media/velora-2.0-launch-cover.png)](https://github.com/Ajayace03/velora-agent-vscode/releases/download/v2.0.0/velora-2.0-launch.mp4)

▶ **[Watch the 1-minute launch film](https://github.com/Ajayace03/velora-agent-vscode/releases/download/v2.0.0/velora-2.0-launch.mp4)** (MP4, 7.7 MB, attached to the [v2.0.0 release](https://github.com/Ajayace03/velora-agent-vscode/releases/tag/v2.0.0)).

- 📦 **Users:** see the [extension README](extension/README.md) for features, setup and usage.
- 🔒 **Security and privacy:** [SECURITY.md](SECURITY.md): what is sent to AI models (never file contents), when your code runs, how secrets are kept.
- 🚀 **Releasing:** [docs/RELEASE.md](docs/RELEASE.md): one-time setup, release steps, the manual checklist. Test coverage: [docs/TEST_PLAN.md](docs/TEST_PLAN.md).
- 🐍 **Python package and CLI:** [core/README.md](core/README.md) (`pip install velora-agent`).
- 🗺️ **Design:** the [Velora 2.0 proposal](docs/VELORA_PLAN.md).

## Install

| Where | How |
|---|---|
| **VS Code** | Extensions → search **Velora** (VS Code Marketplace, `cryptarchs.velora`) |
| **Cursor, Windsurf, Antigravity, Kiro, Trae, VSCodium** | Extensions → search **Velora** (served from [Open VSX](https://open-vsx.org/extension/cryptarchs/velora)) |
| **Any editor, manually** | Download the `.vsix` from [Releases](https://github.com/Ajayace03/velora-agent-vscode/releases) → Extensions → `…` → *Install from VSIX* |
| **Terminal / CI** | `pip install velora-agent`, then `velora run --project-path . --persona Developer --offline` |
| **AI agents (MCP)** | `uvx --from velora-agent velora mcp`, or run **Velora: Set Up MCP Server for AI Agents** in the editor |

## Repository layout

```
velora/
├── extension/              # Editor extension (TypeScript) — published to the VS Code Marketplace / Open VSX
│   ├── src/                # extension.ts, coreClient.ts (JSON-RPC), agentRunner.ts, pythonEnv.ts, settings.ts, webview.ts, …
│   ├── scripts/            # bundle-core.mjs: copies core/ into the extension before packaging
│   └── package.json
├── core/                   # velora-agent: the Python core (Python 3.11+)
│   ├── src/velora/         # cli, rpc, pipeline, phases, scan/analysis/rules/grouping/planner/health, llm, providers/
│   ├── tests/
│   ├── pyproject.toml
│   └── requirements.lock   # exact, hash-pinned dependencies used by the extension
├── corpus/                 # 15 sample messy projects (projects.toml): tests and `velora eval` restructure them end to end
├── docs/                   # Release guide, test plan, design proposal and generation plan
└── .github/workflows/      # ci.yml (OS × Python matrix, both VS Code versions, evaluation), release.yml
```

The extension starts the core with `python -m velora rpc` and talks to it over JSON-RPC 2.0 on stdin/stdout. The core can also be used directly: `velora run --project-path … --persona …`.

## Development

Requirements: Node.js 22+, Python 3.11+, [uv](https://docs.astral.sh/uv/).

```bash
# Python core
cd core
uv venv && uv pip install --require-hashes -r requirements.lock
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v      # Windows: .venv\Scripts\python

# Extension
cd ../extension
npm install
npm run compile            # TypeScript + copies the core into extension/core
npm test                   # latest VS Code   (set VELORA_TEST_PYTHON=<python with core deps> to include real-core tests)
npx vscode-test --label minimum    # the oldest supported VS Code (1.85)
npm run package            # builds the .vsix
```

Press `F5` with the repository open to launch the Extension Development Host.

Evaluate (offline by default; add `--model gemini:<model>` etc. to compare real models):

```bash
PYTHONPATH=core/src python -m velora eval --corpus corpus --out eval-report
```

After changing Python dependencies in `core/pyproject.toml`, regenerate the lockfile:

```bash
cd core
uv pip compile pyproject.toml --universal --python-version 3.11 --generate-hashes -o requirements.lock
```

## Owner

Velora is built and maintained by **Ajay Bharathi A** ([@Ajayace03](https://github.com/Ajayace03)), published by **Cryptarchs**. Report bugs and ideas in [Issues](https://github.com/Ajayace03/velora-agent-vscode/issues); report security problems privately as described in [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
