# Choose how Velora thinks

| Provider | What you need | Tokens |
|---|---|---|
| **offline** | nothing | none: rules and the import graph plan the layout, docs come from templates |
| **gemini** | a Google API key (*Velora: Set Google API Key*) | about 3-10k per run |
| **openaiCompatible** | a base URL and model (Ollama, LM Studio, OpenAI) | depends on the server |
| **editor** | GitHub Copilot or another editor model | counted by your editor |

Every provider plans the same way: the AI only names folders and writes prose. Moving files,
rewriting imports, generating files and verifying are always local.

Set it with **velora.provider** in Settings.
