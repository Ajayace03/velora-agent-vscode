"""Command-line interfaces: argparse (with sub-commands), click and typer."""
from __future__ import annotations

import ast
from dataclasses import dataclass, field

from velora.facts.common import Trees, dotted, first_line, keyword, literal, source


@dataclass
class CliOption:
    name: str                  # "--limit, -l" or "path"
    kind: str                  # "option", "flag" or "argument"
    type: str = ""
    default: str = ""
    help: str = ""
    required: bool = False
    choices: list[str] = field(default_factory=list)


@dataclass
class CliCommand:
    name: str                  # "" for the program itself, else the sub-command ("init", "db migrate")
    help: str
    options: list[CliOption]
    file: str
    line: int
    framework: str             # argparse, click, typer
    function: str = ""         # the function that runs it (click/typer), or the parser variable


def _text(node: ast.AST | None) -> str:
    value = literal(node)
    if isinstance(value, str):
        return value
    return "" if value is None and node is None else (str(value) if value is not None else source(node))


def _argparse_option(call: ast.Call) -> CliOption | None:
    flags = [literal(a) for a in call.args if isinstance(literal(a), str)]
    if not flags:
        return None
    action = literal(keyword(call, "action"))
    positional = not flags[0].startswith("-")
    kind = "argument" if positional else ("flag" if action in ("store_true", "store_false", "count") else "option")
    required = literal(keyword(call, "required"))
    choices = literal(keyword(call, "choices"))
    type_node = keyword(call, "type")
    return CliOption(
        name=", ".join(sorted(flags, key=lambda f: (not f.startswith("--"), f))),
        kind=kind, type=source(type_node) if type_node is not None else "",
        default=_text(keyword(call, "default")) if keyword(call, "default") is not None else "",
        help=_text(keyword(call, "help")),
        required=bool(required) if required is not None else positional,
        choices=[str(c) for c in choices] if isinstance(choices, list) else [])


def _argparse(path: str, tree: ast.Module) -> list[CliCommand]:
    parsers: dict[str, CliCommand] = {}        # variable -> command
    subparser_groups: dict[str, str] = {}      # variable of add_subparsers() -> parent parser variable
    for node in ast.walk(tree):
        if not (isinstance(node, (ast.Assign, ast.Expr)) and isinstance(getattr(node, "value", None), ast.Call)):
            continue
        call = node.value
        assert isinstance(call, ast.Call)
        name = dotted(call.func)
        target = node.targets[0].id if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) else None
        if name.endswith("ArgumentParser") and target:
            parsers[target] = CliCommand("", _text(keyword(call, "description")), [], path, node.lineno,
                                         "argparse", target)
        elif isinstance(call.func, ast.Attribute):
            owner = dotted(call.func.value)
            if call.func.attr == "add_subparsers" and target and owner in parsers:
                subparser_groups[target] = owner
            elif call.func.attr == "add_parser" and owner in subparser_groups and call.args:
                sub_name = literal(call.args[0])
                parent = parsers[subparser_groups[owner]]
                if isinstance(sub_name, str):
                    full = f"{parent.name} {sub_name}".strip()
                    command = CliCommand(full, _text(keyword(call, "help") or keyword(call, "description")), [],
                                         path, node.lineno, "argparse", target or full)
                    parsers[target or f"_{full}"] = command
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_argument":
            owner = dotted(node.func.value)
            if owner in parsers and (option := _argparse_option(node)):
                parsers[owner].options.append(option)
    return list(parsers.values())


def _decorator_name(deco: ast.AST) -> tuple[str, ast.Call | None]:
    if isinstance(deco, ast.Call):
        return dotted(deco.func), deco
    return dotted(deco), None


def _click(path: str, tree: ast.Module) -> list[CliCommand]:
    commands = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        command_call = None
        is_command = False
        options = []
        for deco in node.decorator_list:
            name, call = _decorator_name(deco)
            leaf = name.rsplit(".", 1)[-1]
            if leaf in ("command", "group") and (name.startswith("click.") or "." in name):
                is_command, command_call = True, call
            elif leaf in ("option", "argument") and call is not None and name.startswith("click."):
                flags = [literal(a) for a in call.args if isinstance(literal(a), str)]
                if not flags:
                    continue
                is_flag = literal(keyword(call, "is_flag"))
                kind = "argument" if leaf == "argument" else ("flag" if is_flag else "option")
                default = keyword(call, "default")
                options.append(CliOption(", ".join(flags), kind, source(keyword(call, "type")) if keyword(call, "type") else "",
                                         _text(default) if default is not None else "", _text(keyword(call, "help")),
                                         bool(literal(keyword(call, "required"))) or leaf == "argument"))
        if is_command and any(dotted(d.func if isinstance(d, ast.Call) else d).startswith("click.")
                              for d in node.decorator_list):
            explicit = literal(command_call.args[0]) if command_call is not None and command_call.args else None
            name = explicit if isinstance(explicit, str) else node.name.replace("_", "-")
            commands.append(CliCommand(name, first_line(ast.get_docstring(node)), options,   # click shows them in this order
                                       path, node.lineno, "click", node.name))
    return commands


def _typer(path: str, tree: ast.Module) -> list[CliCommand]:
    apps = {t.id for node in tree.body if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
            and dotted(node.value.func).endswith("Typer") for t in node.targets if isinstance(t, ast.Name)}
    if not apps:
        return []
    commands = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for deco in node.decorator_list:
            name, call = _decorator_name(deco)
            owner, _, leaf = name.rpartition(".")
            if owner not in apps or leaf != "command":
                continue
            explicit = literal(call.args[0]) if call is not None and call.args else None
            options = []
            args = node.args.args
            defaults = [None] * (len(args) - len(node.args.defaults)) + list(node.args.defaults)
            for arg, default in zip(args, defaults):
                help_text, default_text, kind = "", "", "argument" if default is None else "option"
                if isinstance(default, ast.Call) and dotted(default.func).rsplit(".", 1)[-1] in ("Option", "Argument"):
                    kind = "argument" if dotted(default.func).endswith("Argument") else "option"
                    help_text = _text(keyword(default, "help"))
                    default_text = _text(default.args[0]) if default.args else ""
                elif default is not None:
                    default_text = _text(default)
                type_text = source(arg.annotation) if arg.annotation is not None else ""
                if kind == "option" and type_text == "bool":
                    kind = "flag"
                display = arg.arg if kind == "argument" else "--" + arg.arg.replace("_", "-")
                options.append(CliOption(display, kind, type_text, default_text, help_text, kind == "argument"))
            commands.append(CliCommand(explicit if isinstance(explicit, str) else node.name.replace("_", "-"),
                                       first_line(ast.get_docstring(node)), options, path, node.lineno, "typer",
                                       node.name))
    return commands


def find_cli(trees: Trees) -> list[CliCommand]:
    commands: list[CliCommand] = []
    for path, tree in trees.modules():
        leaf = path.rsplit("/", 1)[-1]
        if leaf.startswith("test_") or leaf == "conftest.py":
            continue
        commands += _argparse(path, tree) + _click(path, tree) + _typer(path, tree)
    return commands
