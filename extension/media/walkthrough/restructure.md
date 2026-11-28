# Restructure a project

1. Open the project folder and run **Velora: Start Project Refactoring**.
2. Pick your role (Developer, Data Scientist, Researcher, Student) and say what bothers you.
3. Review the plan: every file's new place, with the reason. Edit any destination.
4. Apply it:
   - **Copy**: writes `structured_project/`; your project is untouched.
   - **Git branch**: restructures in place on a new branch, as one commit.

Velora rewrites imports, notebooks, config files and data paths, and generates
`pyproject.toml`, CI, `AGENTS.md`, `MIGRATION.md`, a README and an API reference.

Prefer the git branch? Set **velora.defaultMode** to `git`.
