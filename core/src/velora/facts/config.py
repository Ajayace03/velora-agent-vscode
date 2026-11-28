"""Configuration: environment variables (with their defaults from the code) and the
config files the code reads (with their top-level keys)."""
from __future__ import annotations

import ast
import configparser
import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from velora.facts.common import Trees, dotted, keyword, literal, source

CONFIG_SUFFIXES = {".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".env"}
TOOL_CONFIGS = {"pyproject.toml", "setup.cfg", "tox.ini", ".pre-commit-config.yaml", "mkdocs.yml", "package.json",
                "docker-compose.yml", "docker-compose.yaml", ".env.example"}
_YAML_KEY = re.compile(r"^([A-Za-z_][\w.-]*)\s*:", re.M)


@dataclass
class ConfigVar:
    name: str
    default: str | None = None        # as written in the code ("20", "sqlite:///app.db"); None: no default
    required: bool = False            # read with os.environ["X"]: fails when unset
    used_in: list[str] = field(default_factory=list)   # "path:line"


@dataclass
class ConfigFile:
    path: str
    format: str
    keys: list[str]
    read_by: list[str]


def _default_text(node: ast.AST | None) -> str | None:
    if node is None:
        return None
    value = literal(node)
    if isinstance(value, (str, int, float, bool)):
        return str(value)
    return source(node, 60)


def find_env_vars(trees: Trees) -> list[ConfigVar]:
    found: dict[str, ConfigVar] = {}

    def note(name, default, required, path, line):
        var = found.setdefault(name, ConfigVar(name))
        if var.default is None and default is not None:
            var.default = default
        var.required = var.required or required
        where = f"{path}:{line}"
        if where not in var.used_in:
            var.used_in.append(where)

    for path, tree in trees.modules():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = dotted(node.func)
                is_getenv = name in ("os.getenv", "getenv")
                is_environ = name.endswith("environ.get") or name.endswith("environ.setdefault")
                if (is_getenv or is_environ) and node.args:
                    key = literal(node.args[0])
                    if isinstance(key, str):
                        default = node.args[1] if len(node.args) > 1 else keyword(node, "default")
                        note(key, _default_text(default), False, path, node.lineno)
            elif isinstance(node, ast.Subscript) and dotted(node.value).endswith("environ") \
                    and isinstance(node.ctx, ast.Load):
                key = literal(node.slice)
                if isinstance(key, str):
                    note(key, None, True, path, node.lineno)
    return sorted(found.values(), key=lambda v: v.name)


def _keys(path: Path) -> tuple[str, list[str]]:
    suffix = path.suffix.lower()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")[:200_000]
        if suffix == ".json":
            data = json.loads(text)
            return "json", list(data)[:40] if isinstance(data, dict) else []
        if suffix == ".toml":
            return "toml", list(tomllib.loads(text))[:40]
        if suffix in (".yaml", ".yml"):
            return "yaml", list(dict.fromkeys(_YAML_KEY.findall(text)))[:40]
        if suffix in (".ini", ".cfg"):
            parser = configparser.ConfigParser()
            parser.read_string(text)
            return "ini", parser.sections()[:40]
        if suffix == ".env":
            return "env", [line.split("=", 1)[0].strip() for line in text.splitlines()
                           if "=" in line and not line.lstrip().startswith("#")][:40]
    except (ValueError, json.JSONDecodeError, tomllib.TOMLDecodeError, configparser.Error):
        pass
    return suffix.lstrip("."), []


def find_config_files(trees: Trees) -> list[ConfigFile]:
    analysis = trees.analysis
    root = trees.root
    readers: dict[str, list[str]] = {}
    for path, facts in analysis.modules.items():
        for value in facts.data_paths:
            if PurePosixPath(value).suffix.lower() not in CONFIG_SUFFIXES:
                continue
            for candidate in (value.lstrip("./"), (PurePosixPath(path).parent / value).as_posix()):
                if (root / candidate).is_file():
                    readers.setdefault(candidate, []).append(path)
                    break
    for rel in analysis.inventory.paths():
        name = rel.rsplit("/", 1)[-1]
        if "/" not in rel and PurePosixPath(rel).suffix.lower() in CONFIG_SUFFIXES and name not in TOOL_CONFIGS \
                and not name.startswith("."):
            readers.setdefault(rel, [])
    files = []
    for rel, read_by in sorted(readers.items()):
        if rel.rsplit("/", 1)[-1] in TOOL_CONFIGS:
            continue
        fmt, keys = _keys(root / rel)
        files.append(ConfigFile(rel, fmt, keys, sorted(set(read_by))))
    return files
