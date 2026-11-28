"""Host-agent mode: the calling agent's model does Velora's thinking (zero Velora tokens).

Used by the MCP server. Velora plans locally and hands the agent the same compact
prompt its own AI call would send (groups of modules, never file contents); the agent
answers with folders, and that answer goes through exactly the validation and fallback
rules an AI answer gets. Documentation prose can come from the agent too.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from pydantic import ValidationError

from velora import llm
from velora.ai_planner import GroupPlan, build_plan_request
from velora.analysis import analyze_project
from velora.common import PHASE1_METADATA_FILE
from velora.docs_writer import DocsProse
from velora.pipeline import PLANS_DIR, RunOptions, create_plan, load_plan, work_dir_for
from velora.planner import prepare_layout
from velora.providers.base import ModelResult, ProviderError, Usage


class HostAnswerProvider:
    """Replays the calling agent's answer as if a model had given it (no tokens)."""
    name = "host"
    model = "the calling agent"

    def __init__(self, plan: GroupPlan):
        self.plan = plan

    def complete(self, prompt: str, *, schema=None, thinking="low") -> ModelResult:
        if schema is GroupPlan:
            return ModelResult(text=self.plan.model_dump_json(), parsed=self.plan, usage=Usage())
        raise ProviderError("Not answered by the calling agent.")


def planning_request(work_dir: Path, plan_id: str) -> dict | None:
    """The compact planning prompt for a saved plan's project, or None when the rules
    already decide every folder (nothing for a model to choose)."""
    record = load_plan(work_dir, plan_id)
    project_root = Path(record["projectRoot"])
    metadata = json.loads((Path(work_dir) / PHASE1_METADATA_FILE).read_text(encoding="utf-8"))["metadata"]
    analysis = analyze_project(project_root, [Path(work_dir), Path(record["outputRoot"])])
    layout = prepare_layout(analysis, record["options"]["persona"], project_root)
    request = build_plan_request(analysis, layout, metadata)
    if request is None:
        return None
    return {"prompt": request.prompt, "groups": [g.id for g in request.groups],
            "answerSchema": GroupPlan.model_json_schema()}


def parse_folders(folders) -> GroupPlan:
    try:
        return GroupPlan.model_validate({"folders": folders})
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(p) for p in first.get("loc", ()))
        raise ValueError(f"folders is not valid ({where}: {first.get('msg')}). "
                         "Expected [{\"folder\": \"src/pkg/sub\", \"groups\": [\"g1\"], \"reason\": \"...\"}].") from e


def plan_with_answer(options: RunOptions, folders, emit: Callable[[dict], None]) -> dict:
    """Plans like an AI run, with the calling agent's folder answer standing in for the
    model. Groups the agent leaves out, and folders that break the rules, fall back to
    the offline rules (reported in `notes`)."""
    answer = parse_folders(folders)
    previous = llm._provider
    llm.configure(HostAnswerProvider(answer))
    try:
        options.offline = False
        options.max_tokens = 0     # the agent's tokens are not Velora's budget
        result = create_plan(options, emit)
    finally:
        llm.configure(previous)
    # Record where the plan came from.
    path = work_dir_for(options.project_path, options.work_dir) / PLANS_DIR / f"{result['planId']}.json"
    if path.exists():
        record = json.loads(path.read_text(encoding="utf-8"))
        if record["plan"].get("source") == "ai":
            record["plan"]["source"] = "host"
        record["options"]["offline"] = True   # applying needs no model: docs come from templates or the agent
        path.write_text(json.dumps(record, indent=1), encoding="utf-8")
    if result.get("source") == "ai":
        result["source"] = "host"
    return result


def docs_schema() -> dict:
    return DocsProse.model_json_schema()
