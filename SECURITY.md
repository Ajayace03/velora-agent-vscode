# Security and privacy

## What Velora sends to an AI model

Only when an AI provider is used (`velora.provider` = `gemini`, `openaiCompatible` or `editor`). Offline mode and the MCP server send nothing.

- **Planning (one call):** the persona, your stated goals (capped at 240 characters), detected frameworks, a count of files already placed per folder, and groups of module **names** with up to six symbol names each. **Never file contents.**
- **Documentation (one call):** the project name, folder names, entry-point paths, dependency names, and the first line of module docstrings (capped in size). **Never file contents.**
- **Deep docs (optional, one call, only with `velora.docs.depth` = `deep`):** the facts Velora found in the code (module, class and function names and signatures, endpoints, commands, settings names and first docstring lines), capped in size. **Never file contents.** Every name in the answer is checked against the code.
- **Repair (rare, one call):** for imports that could not be fixed locally: the file path, line, the import statement, and up to five candidate module names.

Each call has a token budget (`velora.maxTokensPerRun`, default 10,000). Git remote URLs are stripped of credentials and never sent.

## Running your code

Velora reads your code with `ast` and LibCST; it never imports or runs it unless you turn on one of these:

| Setting | Runs |
|---|---|
| `velora.runEntryPoints` | Each entry point, for up to 10 seconds |
| `velora.verify.runImportSmokeTest` | An import of every module |
| `velora.verify.runTests` | Your pytest suite |

All three run on a **scratch copy** of the project, so whatever the code writes never reaches your project or Velora's git commit. Velora's API keys are **removed from the environment** first, so your code never sees them.

## Secrets

- The Gemini and OpenAI-compatible API keys are stored in the editor's secure storage (`SecretStorage`), never in settings files. A key found in the old 1.x setting is moved there automatically.
- Keys reach the Python core only through its process environment, are never logged, and are never passed to the project's code (see above).

## Changes to your project

- **Copy mode** writes only `<project>/structured_project`, and only replaces a folder that Velora created itself (marked with `.velora-output`).
- **Git-branch mode** needs a clean working tree, works on a new `velora/restructure-<time>` branch, makes one commit, and rolls back completely on any failure. Git commands are limited to the project folder.
- Every plan is validated before it is applied: destinations must stay inside the target folder (absolute paths and `..` are rejected), invented files are ignored, and no Python file is placed under a name Python cannot import.
- Generated files never overwrite existing ones. Every run can be undone (`Velora: Undo Last Run`, `velora undo`).

## Supply chain

- The core's Python dependencies are installed from a hash-pinned lockfile (`pip --require-hashes`) into a private virtual environment in the editor's storage.
- The extension's webview uses a strict Content-Security-Policy with a per-load nonce and builds the page with `textContent` only.
- Release builds run in GitHub Actions; PyPI publishing uses trusted publishing (no stored token), and publishing needs approval in the `release` environment.

## MCP server

`velora mcp` is a local stdio server; it opens no network ports and calls no AI model. It acts with your user's file permissions on the project path the calling agent gives it; changes follow the same rules as above and can be undone with `velora_undo`.

## Reporting a vulnerability

Please report security issues privately through GitHub's **Report a vulnerability** button on the [repository's Security tab](https://github.com/Ajayace03/velora-agent-vscode/security), not in public issues. You will get a reply within a week.
