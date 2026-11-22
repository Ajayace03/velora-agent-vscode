# velora-agent

The Python core of [Velora](../extension/README.md): it restructures a Python project, rewrites its imports, generates missing files and documentation, and verifies the result. The editor extension runs it over JSON-RPC; it also works on its own from a terminal.

## Usage

```bash
export GOOGLE_API_KEY=...            # PowerShell: $env:GOOGLE_API_KEY = "..."
velora run --project-path path/to/project --persona Developer \
           --pain-points "messy imports,no docs" --use-cases "src layout,docs"
velora rpc                           # JSON-RPC over stdio (used by the extension)
velora version
```

The restructured project is written to `<project>/structured_project`; the original files are not changed.

## Development

```bash
cd core
uv venv && uv pip install -r requirements.lock      # exact, hash-pinned dependencies
PYTHONPATH=src python -m unittest discover -s tests -v
```

Regenerate the lockfile after changing dependencies in `pyproject.toml`:

```bash
uv pip compile pyproject.toml --universal --python-version 3.11 --generate-hashes -o requirements.lock
```

## Layout

| Module | Role |
|---|---|
| `cli.py` | `velora` command |
| `rpc.py` | JSON-RPC 2.0 server over stdio |
| `pipeline.py` | Runs the phases in order |
| `discovery.py` / `restructure.py` / `documentation.py` | Phases 1–3 |
| `llm.py` | The only way the pipeline calls an AI model; tracks token usage |
| `providers/` | Model providers (Gemini today) |
| `common.py` | Shared constants and file helpers |
