"""Groups loose Python modules by how they import each other, and names each group.

Deterministic (seeded) so the same project always gives the same groups.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import networkx as nx

from velora.common import importable_name
from velora.analysis import ProjectAnalysis

# Words in module names mapped to a folder name for the group.
CATEGORY_WORDS = {
    "data": {"data", "dataset", "datasets", "loader", "loaders", "load", "loading", "preprocess",
             "preprocessing", "clean", "cleaning", "etl", "ingest", "ingestion", "feature", "features",
             "transform", "transforms", "pipeline"},
    "models": {"model", "models", "train", "training", "trainer", "predict", "prediction", "inference",
               "evaluate", "evaluation", "metrics", "network", "net", "nn", "classifier", "regressor"},
    "utils": {"util", "utils", "helper", "helpers", "tool", "tools", "common", "misc", "shared"},
    "api": {"api", "route", "routes", "view", "views", "endpoint", "endpoints", "server", "handler",
            "handlers", "app"},
    "db": {"db", "database", "schema", "schemas", "orm", "repository", "repositories", "crud", "migration"},
    "visualization": {"plot", "plots", "plotting", "viz", "visualize", "visualise", "visualization",
                      "chart", "charts", "dashboard"},
    "cli": {"cli", "command", "commands", "console"},
    "config": {"config", "configs", "settings", "conf", "constants"},
    "services": {"service", "services", "client", "clients", "integration", "integrations"},
}
_NOISE = {"main", "run", "my", "new", "old", "final", "copy", "temp", "tmp", "test", "script",
          "file", "module", "v1", "v2", "v3", "lib", "core", "base", "project"}


@dataclass
class Group:
    id: str
    modules: list[str]
    label: str
    entry_points: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)   # other group ids

    @property
    def names(self) -> list[str]:
        return [PurePosixPath(m).stem for m in self.modules]


def _tokens(stem: str) -> list[str]:
    stem = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", stem)
    return [t for t in re.split(r"[_\W]+", stem.lower()) if t and not t.isdigit()]


def _categories(stem: str) -> set[str]:
    tokens = set(_tokens(stem))
    return {cat for cat, words in CATEGORY_WORDS.items() if tokens & words}


# When a name matches several categories (model_utils), the more specific one wins.
_CATEGORY_PRIORITY = ["api", "db", "models", "data", "visualization", "cli", "services", "config", "utils"]


def primary_category(stem: str) -> str | None:
    cats = _categories(stem)
    return next((c for c in _CATEGORY_PRIORITY if c in cats), None)


def label_for(modules: list[str], analysis: ProjectAnalysis) -> str:
    """A folder name for a group: the most common category word, then the most common
    meaningful token shared by 2+ modules, then the most imported module's name."""
    stems = [PurePosixPath(m).stem for m in modules]
    cats = Counter(cat for stem in stems for cat in _categories(stem))
    if cats:
        best = max(cats.values())
        return sorted(c for c, n in cats.items() if n == best)[0]
    tokens = Counter(t for stem in stems for t in set(_tokens(stem)) if t not in _NOISE)
    shared = [t for t, n in tokens.most_common() if n >= 2 and t.isidentifier()]
    if shared:
        return importable_name(shared[0])   # a group of import_*.py modules must not become `import/`
    central = max(modules, key=lambda m: (len(analysis.importers(m)), -len(m), m))
    stem = PurePosixPath(central).stem.lower()
    return importable_name(stem) if stem.isidentifier() else "core"


def group_modules(analysis: ProjectAnalysis, loose: list[str]) -> list[Group]:
    """1. Modules whose names say what they are (routes.py, db_utils.py) join that
    category's group. 2. The rest are clustered by who imports whom. 3. Clusters are
    named from their modules; a single module named like a group joins it."""
    labelled: dict[str, set[str]] = {}
    uncategorized: list[str] = []
    for module in loose:
        category = primary_category(PurePosixPath(module).stem)
        if category:
            labelled.setdefault(category, set()).add(module)
        else:
            uncategorized.append(module)

    rest = set(uncategorized)
    graph = nx.Graph()
    graph.add_nodes_from(uncategorized)
    graph.add_edges_from((a, b) for a, b in analysis.graph.edges if a in rest and b in rest)
    communities = (nx.community.louvain_communities(graph, seed=0) if graph.number_of_edges()
                   else [{m} for m in uncategorized])

    singles: list[str] = []
    for community in communities:
        members = sorted(community)
        if len(members) == 1:
            singles.append(members[0])
            continue
        label = label_for(members, analysis)
        labelled.setdefault(label, set()).update(members)

    # A single module named like a group's label belongs in that group.
    for single in list(singles):
        stem = PurePosixPath(single).stem.lower()
        if stem in labelled:
            labelled[stem].add(single)
            singles.remove(single)

    groups: list[Group] = []
    ordered = sorted(labelled.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ordered += [(PurePosixPath(s).stem.lower(), {s}) for s in sorted(singles)]
    module_group: dict[str, str] = {}
    for i, (label, members) in enumerate(ordered, start=1):
        gid = f"g{i}"
        mods = sorted(members)
        for m in mods:
            module_group[m] = gid
        facts = [analysis.modules.get(m) for m in mods]
        groups.append(Group(
            id=gid, modules=mods, label=label,
            entry_points=[m for m, f in zip(mods, facts) if f and f.is_entry_point],
            symbols=[s for f in facts if f for s in (f.classes + f.functions)][:12],
        ))
    for group in groups:
        deps = {module_group[t] for m in group.modules for t in analysis.graph.successors(m)
                if t in module_group and module_group[t] != group.id}
        group.depends_on = sorted(deps)
    return groups
