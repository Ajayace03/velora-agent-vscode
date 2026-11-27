"""Command line for terminals and CI, plus `velora rpc` for the editor extension.

    velora run       plan and apply in one go (copy mode by default, --mode git for a branch)
    velora plan      plan only; prints the plan (nothing is changed)
    velora apply     apply a saved plan (--plan-id), in copy or git mode
    velora docs      update Velora's docs from the code (nothing moves; undo with velora undo)
    velora sync      place new files in an already-restructured project
    velora undo      undo the last run (or --run-id)
    velora verify    check the last run's result again (exit code 0 = no new problems)
    velora history   list runs
    velora mcp       MCP server over stdio, for AI agents (zero Velora tokens)
    velora estimate  expected AI tokens (no AI calls)
    velora eval      evaluate models on the corpus
    velora facts     what Velora finds in a project (endpoints, CLI, config, API)
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback

if sys.version_info < (3, 11):
    sys.exit(f"Velora needs Python 3.11 or newer; this is Python {sys.version.split()[0]}.")


def _emit(entry: dict) -> None:
    print(json.dumps(entry), flush=True)


def _options(args: argparse.Namespace):
    from velora import llm
    from velora.pipeline import DEFAULT_MAX_TOKENS, RunOptions
    if not args.offline:
        llm.configure_from_env(model=args.model)
    return RunOptions(
        project_path=args.project_path, persona=args.persona, pain_points=args.pain_points,
        use_cases=args.use_cases, success_metrics=args.success_metrics,
        work_dir=args.work_dir, output_dir=args.output_dir, run_entry_points=args.run_entry_points,
        offline=args.offline,
        max_tokens=DEFAULT_MAX_TOKENS if args.max_tokens is None else args.max_tokens)


def _guarded(action, passed_key: str | None = None) -> int:
    """Runs an action that returns a result dict; prints it as the final JSON line.
    With `passed_key`, a false value there exits with EXIT_CODE_VERIFY_FAILED."""
    from velora.gitops import GitError
    from velora.pipeline import EXIT_CODE_GENERAL_ERROR, PipelineError
    try:
        result = action()
    except PipelineError as e:
        print(f"❌ {e}", file=sys.stderr)
        return e.exit_code
    except (ValueError, GitError) as e:
        print(f"❌ {e}", file=sys.stderr)
        return EXIT_CODE_GENERAL_ERROR
    except Exception:
        traceback.print_exc()
        return EXIT_CODE_GENERAL_ERROR
    _emit({"type": "result", **result})
    if passed_key and result.get(passed_key) is False:
        from velora.pipeline import EXIT_CODE_VERIFY_FAILED
        return EXIT_CODE_VERIFY_FAILED
    return 0


def _add_plan_args(parser: argparse.ArgumentParser) -> None:
    from velora.common import PERSONAS, add_location_args
    add_location_args(parser)
    parser.add_argument("--persona", required=True, choices=PERSONAS, help="Your user persona.")
    parser.add_argument("--pain-points", default="", help="Comma-separated problems, e.g. 'messy imports,no tests'.")
    parser.add_argument("--use-cases", default="", help="Comma-separated goals, e.g. 'src layout,add docs'.")
    parser.add_argument("--success-metrics", default="A functional, easy-to-navigate project structure.")
    parser.add_argument("--model", default=None, help="Gemini model ID (default: VELORA_MODEL or gemini-4-hydrogen).")
    parser.add_argument("--offline", action="store_true",
                        help="No AI: plan with persona rules and import-graph grouping, template docs.")
    parser.add_argument("--max-tokens", type=int, default=None,
                        help="Token budget for the run (default 10000; 0 = no limit). AI steps that would\n"
                             "exceed it fall back to the no-AI path.")
    parser.add_argument("--run-entry-points", action="store_true",
                        help="Run the restructured project's entry points as a smoke test.\n"
                             "This executes the project's code.")


def _add_verify_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--import-smoke", action="store_true",
                        help="Also import every module (on a scratch copy). This executes the project's code.")
    parser.add_argument("--run-tests", action="store_true",
                        help="Also run pytest (on a scratch copy). This executes the project's tests.")
    parser.add_argument("--type-checker", choices=("auto", "off"), default="auto",
                        help="auto: use pyright/basedpyright when installed (default); off: skip it.")
    parser.add_argument("--no-lint", action="store_true", help="Skip the ruff check.")
    parser.add_argument("--project-python", default=None,
                        help="The project's Python for --import-smoke/--run-tests (default: .venv/venv/env).")


GENERATED_KINDS = ("pyproject", "importContract", "ci", "preCommit", "envExample", "agentsMd", "testSkeleton",
                   "migration", "reference", "packageDocstrings", "dataDocs", "projectDocs")


def _add_generate_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--no-generate", action="append", default=[], choices=GENERATED_KINDS, metavar="KIND",
                        help="Do not generate this file (repeatable): " + ", ".join(GENERATED_KINDS) + ".")
    parser.add_argument("--deep-docs", action="store_true",
                        help="One more AI call: docs/ARCHITECTURE.md, folder guides and module summaries,\n"
                             "fact-checked against the code (about 1-2.5k more tokens).")


def _generate_options(args: argparse.Namespace):
    from velora.generate import GenerateOptions
    return GenerateOptions.from_dict({**{kind: False for kind in args.no_generate}, "deepDocs": args.deep_docs})


def _verify_options(args: argparse.Namespace):
    from velora.verify import VerifyOptions
    return VerifyOptions(import_smoke=args.import_smoke, run_tests=args.run_tests, type_checker=args.type_checker,
                         lint=not args.no_lint, python=args.project_python)


def _add_work_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--project-path", type=str, help="Path to the project.")
    parser.add_argument("--work-dir", type=str, help="Velora's work folder (default: derived from the project path).")


def _safe_console() -> None:
    """Progress lines use symbols (✅, 🔍); on a console that cannot show them (Windows
    cp1252, piped output) they become '?' instead of crashing the run."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower().replace("-", "") != "utf8":
            stream.reconfigure(errors="replace")


def main(argv: list[str] | None = None) -> None:
    from velora import __version__
    _safe_console()
    from velora.common import PERSONAS, add_location_args

    parser = argparse.ArgumentParser(prog="velora", description="Velora: restructure, document and verify Python projects.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="Plan and apply in one go.", formatter_class=argparse.RawTextHelpFormatter)
    _add_plan_args(run)
    run.add_argument("--mode", choices=("copy", "git"), default="copy",
                     help="copy: write <project>/structured_project (default).\n"
                          "git: restructure in place on a new branch and commit.")
    _add_verify_args(run)
    _add_generate_args(run)

    plan = commands.add_parser("plan", help="Plan only (nothing is changed).", formatter_class=argparse.RawTextHelpFormatter)
    _add_plan_args(plan)

    apply = commands.add_parser("apply", help="Apply a saved plan.", formatter_class=argparse.RawTextHelpFormatter)
    _add_work_args(apply)
    apply.add_argument("--plan-id", required=True)
    apply.add_argument("--mode", choices=("copy", "git"), default="copy")
    apply.add_argument("--mapping-file", help="JSON file with an edited {old path: new path} mapping.")
    apply.add_argument("--run-entry-points", action="store_true", default=None)
    _add_verify_args(apply)
    _add_generate_args(apply)

    verify = commands.add_parser("verify", help="Check the last run's result again (or --run-id).",
                                 formatter_class=argparse.RawTextHelpFormatter)
    _add_work_args(verify)
    verify.add_argument("--run-id")
    _add_verify_args(verify)

    undo = commands.add_parser("undo", help="Undo the last run (or --run-id).")
    _add_work_args(undo)
    undo.add_argument("--run-id")

    docs = commands.add_parser("docs", help="Update Velora's docs from the code as it is now (nothing moves).",
                               formatter_class=argparse.RawTextHelpFormatter)
    _add_work_args(docs)
    docs.add_argument("--offline", action="store_true", help="Template docs only: no AI call.")
    docs.add_argument("--deep-docs", action="store_true", help="Also write docs/ARCHITECTURE.md (one more AI call).")
    docs.add_argument("--persona", choices=PERSONAS, default=None, help="Default: the persona of the last run.")
    docs.add_argument("--model", default=None, help="Model ID (default: VELORA_MODEL).")
    docs.add_argument("--no-generate", action="append", default=[], metavar="KIND",
                      choices=("envExample", "agentsMd", "reference", "packageDocstrings", "dataDocs", "projectDocs"),
                      help="Do not write this kind of doc (repeatable).")

    sync = commands.add_parser("sync", help="Place new files in a project Velora already restructured.",
                               formatter_class=argparse.RawTextHelpFormatter)
    _add_work_args(sync)
    sync.add_argument("--dry-run", action="store_true", help="Only list where the new files would go.")
    sync.add_argument("--mode", choices=("auto", "git", "inplace"), default="auto",
                      help="auto: a commit on a new branch in a clean git repository, else in place (default).\n"
                           "git: always a new branch (needs a clean working tree).\n"
                           "inplace: move files in place; originals are backed up for velora undo.")
    sync.add_argument("--persona", choices=PERSONAS, default=None, help="Default: the persona of the last run.")
    sync.add_argument("--mapping-file", help="JSON file with edited {new file: destination} placements.")
    _add_verify_args(sync)

    history = commands.add_parser("history", help="List runs.")
    _add_work_args(history)

    est = commands.add_parser("estimate", help="Estimate a run's AI token usage (no AI calls).")
    add_location_args(est)
    est.add_argument("--persona", required=True, choices=PERSONAS)
    est.add_argument("--pain-points", default="")
    est.add_argument("--use-cases", default="")

    ev = commands.add_parser("eval", help="Evaluate models on the corpus (success rates, tokens, time).",
                             formatter_class=argparse.RawTextHelpFormatter)
    ev.add_argument("--corpus", required=True, help="Folder of projects (with projects.toml).")
    ev.add_argument("--model", action="append", default=[],
                    help="offline, gemini:<model> or openai:<model>@<base url> (repeatable; default offline).")
    ev.add_argument("--large", type=int, default=700, help="Files in the generated large project (0 = skip).")
    ev.add_argument("--project", action="append", default=[], help="Only these corpus projects (repeatable).")
    ev.add_argument("--no-tests", action="store_true", help="Do not run the projects' tests.")
    ev.add_argument("--out", help="Folder for report.json and report.md (default: print the Markdown).")
    facts = commands.add_parser("facts", help="Print what Velora finds in a project (endpoints, CLI, config, API...).")
    facts.add_argument("--project-path", required=True)
    facts.add_argument("--persona", choices=PERSONAS, default=None)
    commands.add_parser("rpc", help="Serve JSON-RPC over stdio (used by the editor extension).")
    commands.add_parser("mcp", help="Serve MCP over stdio, for AI agents (Cursor, Copilot, Claude Code, ...).")
    commands.add_parser("version", help="Print the version.")

    args = parser.parse_args(argv)
    if args.command == "version":
        print(__version__)
        return
    if args.command == "facts":
        from velora.facts import build_fact_sheet
        try:
            sheet = build_fact_sheet(args.project_path, persona=args.persona)
        except ValueError as e:
            print(f"❌ {e}", file=sys.stderr)
            sys.exit(1)
        print(json.dumps(sheet.as_dict(), indent=1))
        return
    if args.command == "eval":
        from velora.evaluation import markdown_report, run_eval
        report = run_eval(args.corpus, args.model or ["offline"], args.large, not args.no_tests, args.project or None,
                          progress=lambda line: print(line, file=sys.stderr, flush=True))
        markdown = markdown_report(report)
        if args.out:
            from pathlib import Path
            out = Path(args.out)
            out.mkdir(parents=True, exist_ok=True)
            (out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
            (out / "report.md").write_text(markdown, encoding="utf-8")
            print(f"Wrote {out / 'report.md'} and report.json")
        else:
            print(markdown)
        sys.exit(0 if all(all(m["targets_met"].values()) for m in report["models"]) else 1)
    if args.command == "rpc":
        from velora.rpc import serve_stdio
        serve_stdio()
        return
    if args.command == "mcp":
        from velora.mcp_server import serve_stdio as serve_mcp
        serve_mcp()
        return
    if not args.project_path and not getattr(args, "work_dir", None):
        parser.error("--project-path is required")

    from velora import pipeline
    if args.command == "estimate":
        from velora.common import resolve_locations
        from velora.estimate import estimate_run
        project_root, work_dir, output_root = resolve_locations(args)
        print(json.dumps(estimate_run(project_root, args.persona, pipeline.split_list(args.pain_points),
                                      pipeline.split_list(args.use_cases), [work_dir, output_root])))
    elif args.command == "run":
        sys.exit(_guarded(lambda: pipeline.run_pipeline(_options(args), _emit, mode=args.mode,
                                                        verify=_verify_options(args),
                                                        generate=_generate_options(args))))
    elif args.command == "plan":
        sys.exit(_guarded(lambda: pipeline.create_plan(_options(args), _emit)))
    elif args.command == "apply":
        def do_apply():
            from velora import llm
            llm.configure_from_env()
            mapping = None
            if args.mapping_file:
                with open(args.mapping_file, encoding="utf-8") as f:
                    mapping = json.load(f)
            return pipeline.apply_plan(pipeline.work_dir_for(args.project_path, args.work_dir), args.plan_id, _emit,
                                       file_mapping=mapping, mode=args.mode, run_entry_points=args.run_entry_points,
                                       verify=_verify_options(args), generate=_generate_options(args))
        sys.exit(_guarded(do_apply))
    elif args.command == "verify":
        code = _guarded(lambda: pipeline.verify_run(pipeline.work_dir_for(args.project_path, args.work_dir),
                                                    args.run_id, _verify_options(args)), passed_key="passed")
        sys.exit(code)
    elif args.command == "docs":
        def do_docs():
            from velora import llm
            from velora.docs_update import update_docs
            if not args.offline:
                llm.configure_from_env(model=args.model)
            return update_docs(args.project_path or ".", _emit, offline=args.offline, deep=args.deep_docs,
                               persona=args.persona, turned_off=args.no_generate, work_dir=args.work_dir)
        sys.exit(_guarded(do_docs))
    elif args.command == "sync":
        def do_sync():
            from velora import llm
            from velora.sync import apply_sync
            llm.configure_from_env()
            placements = None
            if args.mapping_file:
                with open(args.mapping_file, encoding="utf-8") as f:
                    placements = json.load(f)
            return apply_sync(args.project_path or ".", _emit, mode=args.mode, persona=args.persona,
                              placements=placements, verify=_verify_options(args), offline=not llm.is_configured(),
                              dry_run=args.dry_run, work_dir=args.work_dir)
        sys.exit(_guarded(do_sync))
    elif args.command == "undo":
        sys.exit(_guarded(lambda: pipeline.undo_run(pipeline.work_dir_for(args.project_path, args.work_dir),
                                                    args.run_id)))
    elif args.command == "history":
        print(json.dumps({"runs": pipeline.list_runs(pipeline.work_dir_for(args.project_path, args.work_dir))},
                         indent=1))
