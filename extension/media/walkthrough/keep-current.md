# Keep it current

**Velora: Update Docs from the Code** rebuilds the README, API reference, data and notebook
docs from the code as it is now. Nothing moves. Only files Velora wrote are refreshed: docs
you wrote are kept. The docs check runs afterwards, and Undo restores the previous docs.

**Velora: Place New Files (Sync)** finds new files that are out of place (a module at the
root, a test next to the code, a notebook, a data file) and moves them into the layout.
Files that are already in place never move. Imports are rewritten and the result is
verified. In a clean git repository it is one commit on a new branch; otherwise the files
are backed up so Undo can put them back.

From a terminal: `velora docs --project-path .` and `velora sync --project-path . --dry-run`.
