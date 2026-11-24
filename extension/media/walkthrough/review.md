# Review and verify

After each run Velora checks the result against your original project. Only **new**
problems count, so problems that were already there don't fail the run:

- syntax, project imports and imported names;
- undefined names (ruff) and, when installed, pyright;
- optionally, importing every module and running your tests (on a scratch copy);
- the docs: commands, links and the API reference.

Broken imports are repaired automatically, and the repairs are listed.

- **Velora: Review Changes from the Last Run**: compare rewritten files side by side.
- **Velora: Verify the Last Run Again**: after you edit the result.
- **Velora: Undo Last Run**: deletes the copy or the branch.

The status bar shows the last run's health score and the tokens it used.
