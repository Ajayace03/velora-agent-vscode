"""Builds the restructuring plan.

The offline planner needs no AI at all: persona rules place every non-Python file
and existing package, import-graph groups decide where loose modules go. The result
uses the same {"file_mapping", "placement_reasons"} shape as the AI planner.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from velora.analysis import ProjectAnalysis
from velora.grouping import Group, group_modules
from velora.rules import Persona, RulePlacement, load_persona, place_by_rules


@dataclass
class Plan:
    file_mapping: dict[str, str]
    placement_reasons: dict[str, str]
    groups: list[Group] = field(default_factory=list)
    package: str = ""
    persona: str = ""
    source: str = "offline"
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "file_mapping": self.file_mapping,
            "placement_reasons": self.placement_reasons,
            "groups": [{"id": g.id, "label": g.label, "modules": g.modules, "entry_points": g.entry_points,
                        "depends_on": g.depends_on} for g in self.groups],
            "package": self.package,
            "persona": self.persona,
            "source": self.source,
            "warnings": self.warnings,
        }


def _entry_folder(persona: Persona) -> str | None:
    return {"scripts": "scripts", "experiments": "experiments"}.get(persona.entry_points)


# Below this many modules (scripts not counted) a project stays flat: sub-packages
# would only add nesting.
MIN_MODULES_FOR_SUBPACKAGES = 6


def place_loose_modules(groups: list[Group], rules: RulePlacement, analysis: ProjectAnalysis) -> tuple[dict, dict]:
    """Destination for every loose module, plus a reason per destination folder."""
    persona = rules.persona
    code_root = persona.code_root.format(package=rules.package).strip("/")
    entry_folder = _entry_folder(persona)
    taken = {d.lower() for d in rules.mapping.values()}
    mapping: dict[str, str] = {}
    reasons: dict[str, str] = {}

    def is_script(module: str, group: Group) -> bool:
        return bool(entry_folder) and module in group.entry_points and not analysis.importers(module)

    library = {g.id: [m for m in g.modules if not is_script(m, g)] for g in groups}
    use_subpackages = persona.group_subpackages and \
        sum(len(mods) for mods in library.values()) >= MIN_MODULES_FOR_SUBPACKAGES

    def claim(path: str, folder: str, reason: str) -> None:
        name = PurePosixPath(path).name
        dest = PurePosixPath(folder, name).as_posix() if folder else name
        if dest.lower() in taken:  # Same file name from two folders: prefix the old folder.
            parent = PurePosixPath(path).parent.name or "root"
            dest = PurePosixPath(folder, f"{parent}_{name}").as_posix() if folder else f"{parent}_{name}"
        taken.add(dest.lower())
        mapping[path] = dest
        reasons.setdefault(folder or "(project root)", reason)

    for group in groups:
        for module in group.modules:
            if not code_root:  # Framework keeps modules where they are (e.g. Django).
                mapping[module] = module
                taken.add(module.lower())
                continue
            if is_script(module, group):
                claim(module, entry_folder or code_root, "Runnable scripts.")
            elif use_subpackages and len(library[group.id]) >= 2:
                claim(module, f"{code_root}/{group.label}",
                      f"Related modules ({', '.join(group.names[:4])}{'…' if len(group.names) > 4 else ''}).")
            else:
                claim(module, code_root, "Application code.")
    return mapping, reasons


def keep_flask_folders_with_app(mapping: dict, reasons: dict, analysis: ProjectAnalysis) -> None:
    """Flask finds templates/ and static/ next to the module that creates the app, so
    they move with it instead of going to assets/."""
    apps = sorted(m for m, f in analysis.modules.items() if f.creates_flask_app and m in mapping)
    if not apps:
        return
    app_dir = PurePosixPath(mapping[apps[0]]).parent
    for path in mapping:
        if path.split("/")[0] in ("templates", "static"):
            mapping[path] = (app_dir / path).as_posix() if app_dir != PurePosixPath(".") else path
    for folder in ("templates", "static"):
        reasons.setdefault((app_dir / folder).as_posix(), "Flask templates and static files, next to the app.")


def data_path_warnings(mapping: dict, analysis: ProjectAnalysis) -> list[str]:
    """Data files the code opens by a path that the plan changes (rewritten in a later step)."""
    warnings = []
    for module, facts in sorted(analysis.modules.items()):
        for literal in facts.data_paths:
            normalized = literal.replace("\\", "/").removeprefix("./")
            new = mapping.get(normalized)
            if new and new != normalized:
                warnings.append(f"{module} opens '{literal}', which moves to '{new}'.")
    return warnings


def offline_plan(analysis: ProjectAnalysis, persona_name: str, project_root: Path,
                 persona_file: Path | None = None) -> Plan:
    persona = load_persona(persona_name, persona_file)
    rules = place_by_rules(analysis, persona, project_root)
    groups = group_modules(analysis, rules.loose_modules)
    loose_mapping, loose_reasons = place_loose_modules(groups, rules, analysis)
    mapping = {**rules.mapping, **loose_mapping}
    reasons = {**rules.reasons, **loose_reasons}
    keep_flask_folders_with_app(mapping, reasons, analysis)
    used_folders = {PurePosixPath(d).parent.as_posix() for d in mapping.values()} | {"(project root)"}
    return Plan(
        file_mapping=mapping,
        placement_reasons={f: r for f, r in reasons.items() if f in used_folders},
        groups=groups, package=rules.package, persona=rules.persona.name, source="offline",
        warnings=data_path_warnings(mapping, analysis),
    )
