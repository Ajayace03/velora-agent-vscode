import argparse
import json
import sys
import traceback

# Checked before importing the phases, which use Python 3.11+ syntax and modules.
if sys.version_info < (3, 11):
    sys.exit(f"Velora needs Python 3.11 or newer; this is Python {sys.version.split()[0]}.")

from common import PERSONAS, add_location_args, resolve_locations
from phase1_discovery import execute_phase1
from phase2_restructure import execute_phase2
from phase3_documentation import execute_phase3

# Exit codes the VS Code extension maps to user-facing messages.
EXIT_CODE_GENERAL_ERROR = 1
EXIT_CODE_PHASE_1_FAILED = 2
EXIT_CODE_PHASE_2_FAILED = 3
EXIT_CODE_PHASE_3_FAILED = 4


def emit(entry: dict):
    """Prints a structured JSON line for the VS Code extension to parse."""
    print(json.dumps(entry), flush=True)


def log_progress(phase, status, message):
    emit({"type": "progress", "phase": phase, "status": status, "message": message})


def split_list(value: str):
    return [item.strip() for item in value.split(',') if item.strip()]


def run_phase(number: int, name: str, exit_code: int, func, *args, **kwargs):
    """Runs one phase; on failure logs it and exits with that phase's exit code."""
    log_progress(number, "Running", f"{name}...")
    try:
        ok = func(*args, **kwargs)
    except Exception as e:
        traceback.print_exc()
        ok = False
        log_progress(number, "Error", f"Phase {number} failed: {e}")
    if not ok:
        log_progress(number, "Error", f"Phase {number} ({name}) failed. See the output above for details.")
        sys.exit(exit_code)
    log_progress(number, "Success", f"{name} complete.")


def main():
    """
    Main orchestrator for the Velora AI Refactoring Agent.
    Gathers all inputs from command-line arguments and runs the three phases in order.
    """
    parser = argparse.ArgumentParser(
        description="Velora AI Project Refactoring Agent",
        formatter_class=argparse.RawTextHelpFormatter
    )
    add_location_args(parser)
    parser.add_argument("--persona", required=True, type=str, choices=PERSONAS, help="Your user persona.")
    parser.add_argument("--pain-points", required=True, type=str, help="Comma-separated list of problems you face.\n(e.g., 'messy imports,no tests')")
    parser.add_argument("--use-cases", required=True, type=str, help="Comma-separated list of what you want the agent to do.\n(e.g., 'create src folder,add docs')")
    parser.add_argument("--success-metrics", type=str, default="A functional, easy-to-navigate project structure.", help="How you will measure success.")
    parser.add_argument("--run-entry-points", action="store_true",
                        help="Run the restructured project's entry points as a smoke test.\nThis executes the project's code.")
    args = parser.parse_args()
    if not args.project_path:
        parser.error("--project-path is required")

    project_root, work_dir, output_root = resolve_locations(args)

    log_progress(0, "Initializing", "Starting the refactoring process...")
    print(f"Project: {project_root}\nOutput:  {output_root}\nWork files: {work_dir}")
    print("-" * 50)

    run_phase(1, "Discovery & Strategy", EXIT_CODE_PHASE_1_FAILED, execute_phase1,
              project_path=str(project_root),
              persona=args.persona,
              pain_points=split_list(args.pain_points),
              use_cases=split_list(args.use_cases) or ["Suggest a clean project structure"],
              success_metrics=args.success_metrics,
              work_dir=work_dir,
              output_root=output_root)

    run_phase(2, "Execution & Refactoring", EXIT_CODE_PHASE_2_FAILED, execute_phase2,
              work_dir=work_dir, output_root=output_root, auto_confirm=True)

    issues = []
    run_phase(3, "Documentation & Verification", EXIT_CODE_PHASE_3_FAILED, execute_phase3,
              work_dir=work_dir, output_root=output_root,
              run_entry_points=args.run_entry_points, issues_out=issues)

    print("-" * 50)
    summary = f"Agent finished! Your new project is ready at: {output_root}"
    if issues:
        summary += f" ({len(issues)} smoke-test issue(s), see the log)"
    log_progress(0, "Complete", summary)
    emit({"type": "result", "outputPath": str(output_root), "issues": issues})


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        sys.exit(EXIT_CODE_GENERAL_ERROR)
