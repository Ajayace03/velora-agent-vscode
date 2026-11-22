# Velora

![Velora AI Agent](extension/images/banner_velora.png)

**Velora restructures messy Python projects into clean, documented ones — safely, with proof the result still works.** It runs as an editor extension (VS Code, Cursor, Windsurf, Antigravity, VSCodium) and as a command-line tool.

- 📦 **Users:** see the [extension README](extension/README.md) for features, setup and usage.
- 🗺️ **Roadmap:** see the [Velora 2.0 proposal](docs/VELORA_PLAN.md).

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
├── corpus/                 # Sample messy projects the tests restructure end to end
└── docs/                   # Proposal and design notes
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

After changing Python dependencies in `core/pyproject.toml`, regenerate the lockfile:

```bash
cd core
uv pip compile pyproject.toml --universal --python-version 3.11 --generate-hashes -o requirements.lock
```

## License

[MIT](LICENSE)
