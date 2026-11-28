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


def code_root_for(rules: RulePlacement) -> str:
    return rules.persona.code_root.format(package=rules.package).strip("/")


def is_script(module: str, group: Group, analysis: ProjectAnalysis, entry_folder: str | None) -> bool:
    """A runnable script nothing imports; goes to scripts/ for personas that use it."""
    return bool(entry_folder) and module in group.entry_points and not analysis.importers(module)


def library_modules(groups: list[Group], rules: RulePlacement, analysis: ProjectAnalysis) -> dict[str, list[str]]:
    entry_folder = _entry_folder(rules.persona)
    return {g.id: [m for m in g.modules if not is_script(m, g, analysis, entry_folder)] for g in groups}


def needs_folder_decisions(groups: list[Group], rules: RulePlacement, analysis: ProjectAnalysis) -> bool:
    """True when there is a real layout decision for an AI to make: the persona uses
    sub-packages, the project keeps code in a code root, and there are enough modules.
    Otherwise every module's place is already fixed by the rules (no AI call needed)."""
    if not code_root_for(rules) or not rules.persona.group_subpackages:
        return False
    library = library_modules(groups, rules, analysis)
    return sum(len(mods) for mods in library.values()) >= MIN_MODULES_FOR_SUBPACKAGES


def place_loose_modules(groups: list[Group], rules: RulePlacement, analysis: ProjectAnalysis,
                        assignments: dict[str, tuple[str, str]] | None = None) -> tuple[dict, dict]:
    """Destination for every loose module, plus a reason per destination folder.

    `assignments` (from the AI planner) maps group id -> (folder, reason) for the
    groups it decided; other groups follow the offline rules. Runnable scripts always
    follow the persona's rule.
    """
    persona = rules.persona
    code_root = code_root_for(rules)
    entry_folder = _entry_folder(persona)
    assignments = assignments or {}
    taken = {d.lower() for d in rules.mapping.values()}
    mapping: dict[str, str] = {}
    reasons: dict[str, str] = {}

    library = library_modules(groups, rules, analysis)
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
            if is_script(module, group, analysis, entry_folder):
                claim(module, entry_folder or code_root, "Runnable scripts.")
            elif group.id in assignments:
                folder, reason = assignments[group.id]
                claim(module, folder, reason or "Related modules.")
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


@dataclass
class Layout:
    """Everything decided locally before any AI call: rule placements and module groups."""
    rules: RulePlacement
    groups: list[Group]


def prepare_layout(analysis: ProjectAnalysis, persona_name: str, project_root: Path,
                   persona_file: Path | None = None) -> Layout:
    persona = load_persona(persona_name, persona_file)
    rules = place_by_rules(analysis, persona, project_root)
    return Layout(rules=rules, groups=group_modules(analysis, rules.loose_modules))


def build_plan(analysis: ProjectAnalysis, layout: Layout,
               assignments: dict[str, tuple[str, str]] | None = None, source: str = "offline") -> Plan:
    rules, groups = layout.rules, layout.groups
    loose_mapping, loose_reasons = place_loose_modules(groups, rules, analysis, assignments)
    mapping = {**rules.mapping, **loose_mapping}
    reasons = {**rules.reasons, **loose_reasons}
    keep_flask_folders_with_app(mapping, reasons, analysis)
    used_folders = {PurePosixPath(d).parent.as_posix() for d in mapping.values()} | {"(project root)"}
    return Plan(
        file_mapping=mapping,
        placement_reasons={f: r for f, r in reasons.items() if f in used_folders},
        groups=groups, package=rules.package, persona=rules.persona.name, source=source,
        warnings=data_path_warnings(mapping, analysis),
    )


def offline_plan(analysis: ProjectAnalysis, persona_name: str, project_root: Path,
                 persona_file: Path | None = None) -> Plan:
    return build_plan(analysis, prepare_layout(analysis, persona_name, project_root, persona_file))
