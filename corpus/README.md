# Velora corpus

Small, realistic messy projects used to test and evaluate Velora. Each folder is one project; [`projects.toml`](projects.toml) gives the persona each is restructured with and what it covers.

| Project | What it covers |
|---|---|
| flat_scripts | Loose student scripts at the root (runnable) |
| data_science | Pipeline scripts, notebooks, CSVs and a model file at the root |
| package_app | An existing package with relative imports and tests |
| flask_api | A Flask API split across loose modules, templates and static files |
| django_site | A Django project whose packages must stay in place |
| src_cycle | Code in src/ imported as `src.x`, with a circular import |
| fastapi_service | A FastAPI service: routers, models, settings from environment variables |
| research_code | Experiments sharing loaders and stats helpers, data next to the code |
| notebooks_heavy | Notebooks importing local helper modules, with magics |
| cli_tool | An argparse CLI with tests that patch modules by name (`mock.patch` strings) |
| existing_errors | A syntax error, an unresolved import, a missing name and a failing test already there |
| streamlit_dashboard | A Streamlit app reading a CSV by relative path |
| mixed_packages | Two packages, loose modules, `import pkg.mod` without alias, `mock.patch` strings |
| sibling_scripts | Scripts in a folder importing their siblings (script-directory imports) |
| ml_pipeline | Train/predict scripts, a JSON config read by relative path, environment variables |

The tests restructure them end to end (`core/tests/test_corpus.py`, `test_workflow.py`, `test_generate.py`, `test_evaluation.py`). `velora eval --corpus corpus` runs all of them, plus a generated 700+ file repository, and reports success rates, tokens and time per model.
