# Velora corpus

Small, realistic messy projects used to test and evaluate Velora (see `core/tests/test_corpus.py`). Each folder is one project.

| Project | What it covers |
|---|---|
| flat_scripts | Loose student scripts at the root (runnable) |
| data_science | Pipeline scripts, notebooks, CSVs and a model file at the root |
| package_app | An existing package with relative imports and tests (runnable) |
| flask_api | A Flask API split across loose modules |
| django_site | A Django project whose packages must stay in place |
| src_cycle | Code in src/ imported as `src.x`, with a circular import (runnable) |
