"""The fact sheet: everything the generated docs say about a project, found locally.

One scan of the (restructured) project: web endpoints, CLI commands, environment
variables with their defaults, config files, the public API, how to run it, the order
of a script pipeline, and the kind of project it is. Every generator and every AI
prompt reads from this sheet, so documents never state anything the code doesn't.
No AI, no code execution.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

from velora.analysis import ProjectAnalysis, analyze_project
from velora.facts.api import ModuleApi, Symbol, find_api
from velora.facts.cli import CliCommand, CliOption, find_cli
from velora.facts.common import Trees
from velora.facts.config import ConfigFile, ConfigVar, find_config_files, find_env_vars
from velora.facts.routes import Route, find_routes, find_web_objects
from velora.facts.running import Pipeline, RunCommand, find_pipeline, find_run_commands

__all__ = ["FactSheet", "build_fact_sheet", "Route", "CliCommand", "CliOption", "ConfigVar", "ConfigFile",
           "ModuleApi", "Symbol", "RunCommand", "Pipeline", "PROFILES"]

PROFILES = ("web", "cli", "library", "data", "research", "student")


@dataclass
class FactSheet:
    root: str
    profiles: list[str] = field(default_factory=list)
    frameworks: list[str] = field(default_factory=list)
    routes: list[Route] = field(default_factory=list)
    cli: list[CliCommand] = field(default_factory=list)
    env_vars: list[ConfigVar] = field(default_factory=list)
    config_files: list[ConfigFile] = field(default_factory=list)
    api: list[ModuleApi] = field(default_factory=list)
    run_commands: list[RunCommand] = field(default_factory=list)
    pipeline: Pipeline = field(default_factory=Pipeline)
    notebooks: list[str] = field(default_factory=list)
    data_files: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)

    def public_symbols(self) -> int:
        return sum(len(m.symbols) for m in self.api if not m.is_test)


def _profiles(sheet: FactSheet, analysis: ProjectAnalysis, persona: str | None) -> list[str]:
    profiles = []
    if sheet.routes or {"django", "flask", "fastapi", "streamlit"} & set(analysis.frameworks):
        profiles.append("web")
    if sheet.cli:
        profiles.append("cli")
    data_signals = "data-science" in analysis.frameworks or sheet.notebooks or len(sheet.data_files) >= 2
    if data_signals or persona == "Data Scientist":
        profiles.append("data")
    if persona == "Researcher":
        profiles.append("research")
    if persona == "Student":
        profiles.append("student")
    servers_or_scripts = any(c.kind in ("server", "script", "module") for c in sheet.run_commands)
    library_api = [m for m in sheet.api if not m.is_test and "." in m.module and m.symbols]
    if library_api and not servers_or_scripts and "web" not in profiles:
        profiles.append("library")
    return profiles or ["library"]


def build_fact_sheet(root: Path, analysis: ProjectAnalysis | None = None, persona: str | None = None) -> FactSheet:
    root = Path(root)
    if not root.is_dir():
        raise ValueError(f"{root} is not a folder")
    if analysis is None:
        analysis = analyze_project(root)
    trees = Trees(analysis)
    sheet = FactSheet(root=str(root), frameworks=list(analysis.frameworks))
    sheet.routes = find_routes(trees)
    sheet.cli = find_cli(trees)
    sheet.env_vars = find_env_vars(trees)
    sheet.config_files = find_config_files(trees)
    sheet.api = find_api(trees)
    sheet.run_commands = find_run_commands(trees, find_web_objects(trees))
    sheet.pipeline = find_pipeline(trees)
    sheet.notebooks = analysis.inventory.paths("notebook")
    sheet.data_files = analysis.inventory.paths("data")
    sheet.profiles = _profiles(sheet, analysis, persona)
    return sheet
