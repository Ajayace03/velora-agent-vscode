"""Command line: `velora run ...` (terminal/CI), `velora rpc` (editor extension), `velora version`."""
from __future__ import annotations

import argparse
import json
import sys
import traceback

if sys.version_info < (3, 11):
    sys.exit(f"Velora needs Python 3.11 or newer; this is Python {sys.version.split()[0]}.")


def _cmd_run(args: argparse.Namespace) -> int:
    from velora import llm
    from velora.pipeline import (
        DEFAULT_MAX_TOKENS, EXIT_CODE_GENERAL_ERROR, PipelineError, RunOptions, run_pipeline,
    )

    if not args.offline:
        llm.configure_from_env(model=args.model)
    options = RunOptions(
        project_path=args.project_path, persona=args.persona, pain_points=args.pain_points,
        use_cases=args.use_cases, success_metrics=args.success_metrics,
        work_dir=args.work_dir, output_dir=args.output_dir, run_entry_points=args.run_entry_points,
        offline=args.offline,
        max_tokens=DEFAULT_MAX_TOKENS if args.max_tokens is None else args.max_tokens)

    def emit(entry: dict) -> None:
        print(json.dumps(entry), flush=True)

    try:
        result = run_pipeline(options, emit)
    except PipelineError as e:
        return e.exit_code
    except Exception:
        traceback.print_exc()
        return EXIT_CODE_GENERAL_ERROR
    emit({"type": "result", **result})
    return 0


def main(argv: list[str] | None = None) -> None:
    from velora import __version__
    from velora.common import PERSONAS, add_location_args

    parser = argparse.ArgumentParser(prog="velora", description="Velora: restructure, document and verify Python projects.")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="Run the full pipeline on a project.",
                              formatter_class=argparse.RawTextHelpFormatter)
    add_location_args(run)
    run.add_argument("--persona", required=True, choices=PERSONAS, help="Your user persona.")
    run.add_argument("--pain-points", default="", help="Comma-separated problems, e.g. 'messy imports,no tests'.")
    run.add_argument("--use-cases", default="", help="Comma-separated goals, e.g. 'src layout,add docs'.")
    run.add_argument("--success-metrics", default="A functional, easy-to-navigate project structure.")
    run.add_argument("--model", default=None, help="Gemini model ID (default: VELORA_MODEL or gemini-4-hydrogen).")
    run.add_argument("--offline", action="store_true",
                     help="No AI: plan with persona rules and import-graph grouping, template docs.")
    run.add_argument("--max-tokens", type=int, default=None,
                     help="Token budget for the run (default 10000; 0 = no limit). AI steps that would\n"
                          "exceed it fall back to the no-AI path.")
    run.add_argument("--run-entry-points", action="store_true",
                     help="Run the restructured project's entry points as a smoke test.\nThis executes the project's code.")

    est = commands.add_parser("estimate", help="Estimate a run's AI token usage (no AI calls).")
    add_location_args(est)
    est.add_argument("--persona", required=True, choices=PERSONAS)
    est.add_argument("--pain-points", default="")
    est.add_argument("--use-cases", default="")

    commands.add_parser("rpc", help="Serve JSON-RPC over stdio (used by the editor extension).")
    commands.add_parser("version", help="Print the version.")

    args = parser.parse_args(argv)
    if args.command == "version":
        print(__version__)
    elif args.command == "rpc":
        from velora.rpc import serve_stdio
        serve_stdio()
    elif args.command == "estimate":
        from velora.common import resolve_locations
        from velora.estimate import estimate_run
        from velora.pipeline import split_list
        if not args.project_path:
            parser.error("--project-path is required")
        project_root, work_dir, output_root = resolve_locations(args)
        print(json.dumps(estimate_run(project_root, args.persona, split_list(args.pain_points),
                                      split_list(args.use_cases), [work_dir, output_root])))
    elif args.command == "run":
        if not args.project_path:
            parser.error("--project-path is required")
        sys.exit(_cmd_run(args))
