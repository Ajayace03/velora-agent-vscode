"""Web endpoints: FastAPI, Flask and Django, found from the code (nothing is run).

FastAPI/Flask: `FastAPI()`/`APIRouter(prefix=)`/`Flask()`/`Blueprint(url_prefix=)` objects,
route decorators (`@router.get("/x")`, `@app.route("/x", methods=[...])`), and mounts
(`include_router(r, prefix=)`, `register_blueprint(bp, url_prefix=)`), across modules.
Django: `urlpatterns` with `path()` / `re_path()` / `include()`, from ROOT_URLCONF or
every urls.py that no other urls.py includes.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass

from velora.common import module_name_for
from velora.facts.common import ImportMap, Trees, dotted, first_line, keyword, literal, source

HTTP_METHODS = ("get", "post", "put", "patch", "delete", "options", "head")
_APP_TYPES = {"FastAPI": "fastapi", "Flask": "flask"}
_ROUTER_TYPES = {"APIRouter": "fastapi", "Blueprint": "flask"}


@dataclass
class Route:
    method: str        # GET, POST, ... or ANY (Django)
    path: str          # full path, e.g. /api/users/{id}
    handler: str       # module.function, or the Django view expression
    file: str
    line: int
    doc: str
    framework: str


@dataclass
class _Object:
    kind: str          # "app" or "router"
    framework: str
    prefix: str


def _join(*parts: str) -> str:
    """'/api' + '/users' + '/' -> '/api/users/' (a trailing slash on the last part is kept)."""
    segments = [p.strip("/") for p in parts if p and p.strip("/")]
    path = "/" + "/".join(segments)
    return path + "/" if segments and parts and parts[-1].endswith("/") else path


def _type_name(call: ast.Call) -> str:
    return dotted(call.func).rsplit(".", 1)[-1]


def find_web_objects(trees: Trees) -> dict[tuple[str, str], _Object]:
    """(file, variable) -> app/router object, for module-level assignments."""
    objects: dict[tuple[str, str], _Object] = {}
    for path, tree in trees.modules():
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                kind = _type_name(node.value)
                for target in node.targets:
                    if not isinstance(target, ast.Name):
                        continue
                    if kind in _APP_TYPES:
                        objects[(path, target.id)] = _Object("app", _APP_TYPES[kind], "")
                    elif kind in _ROUTER_TYPES:
                        prefix = literal(keyword(node.value, "prefix") or keyword(node.value, "url_prefix"))
                        objects[(path, target.id)] = _Object("router", _ROUTER_TYPES[kind],
                                                             prefix if isinstance(prefix, str) else "")
    return objects


def _fastapi_flask_routes(trees: Trees) -> list[Route]:
    analysis = trees.analysis
    objects = find_web_objects(trees)
    raw: list[tuple[tuple[str, str], str, list[str], str, str, int, str]] = []
    mounts: dict[tuple[str, str], list[tuple[tuple[str, str], str | None]]] = {}
    for path, tree in trees.modules():
        imports = ImportMap(analysis, path, tree)

        def owner(node: ast.AST) -> tuple[str, str] | None:
            if isinstance(node, ast.Name):
                return (path, node.id) if (path, node.id) in objects else imports.resolve(node) or (path, node.id)
            return imports.resolve(node)

        module = module_name_for(path) or path
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for deco in node.decorator_list:
                    if not (isinstance(deco, ast.Call) and isinstance(deco.func, ast.Attribute)):
                        continue
                    attr = deco.func.attr
                    if attr not in HTTP_METHODS + ("route", "api_route", "websocket"):
                        continue
                    route_path = literal(deco.args[0]) if deco.args else literal(keyword(deco, "path"))
                    if not isinstance(route_path, str) or not route_path.startswith("/"):
                        continue
                    target = owner(deco.func.value)
                    if target is None:
                        continue
                    if attr in HTTP_METHODS:
                        methods = [attr.upper()]
                    elif attr == "websocket":
                        methods = ["WEBSOCKET"]
                    else:
                        given = literal(keyword(deco, "methods"))
                        methods = [str(m).upper() for m in given] if isinstance(given, list) and given else ["GET"]
                    raw.append((target, route_path, methods, f"{module}.{node.name}", path, node.lineno,
                                first_line(ast.get_docstring(node))))
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr in ("include_router", "register_blueprint") and node.args:
                parent, child = owner(node.func.value), owner(node.args[0])
                if parent and child:
                    prefix = literal(keyword(node, "prefix") or keyword(node, "url_prefix"))
                    mounts.setdefault(child, []).append((parent, prefix if isinstance(prefix, str) else None))

    def prefixes(obj: tuple[str, str], seen: frozenset = frozenset()) -> list[str]:
        info = objects.get(obj)
        if obj in seen:
            return [""]
        parents = mounts.get(obj, [])
        if not parents:
            return [info.prefix if info else ""]
        result = []
        for parent, mount_prefix in parents:
            own = info.prefix if info else ""
            if info and info.framework == "flask" and mount_prefix is not None:
                own, mount_prefix = mount_prefix, ""    # Flask: register_blueprint(url_prefix=) replaces it
            for base in prefixes(parent, seen | {obj}):
                result.append(_join(base, mount_prefix or "", own))
        return result

    routes = []
    for obj, route_path, methods, handler, file, line, doc in raw:
        if obj in objects:
            framework = objects[obj].framework
        else:   # e.g. `def register(app): @app.route(...)`: judge by the file's imports
            imported = {ref.module.split(".")[0] for ref in analysis.modules[file].imports} if file in analysis.modules else set()
            framework = "fastapi" if "fastapi" in imported else "flask"
        for base in prefixes(obj):
            for method in methods:
                routes.append(Route(method, _join(base, route_path) if base.strip("/") else route_path,
                                    handler, file, line, doc, framework))
    return routes


def _django_routes(trees: Trees) -> list[Route]:
    analysis = trees.analysis
    by_module = {module_name_for(p) or "": p for p in analysis.modules}
    urlconfs = [p for p in analysis.modules if p.endswith("urls.py")]
    if not urlconfs:
        return []
    root_conf = None
    for path, tree in trees.modules():
        if path.endswith("settings.py"):
            for node in tree.body:
                if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "ROOT_URLCONF"
                                                        for t in node.targets):
                    value = literal(node.value)
                    root_conf = by_module.get(value) if isinstance(value, str) else None

    def patterns(path: str) -> list[ast.Call]:
        tree = trees.get(path)
        calls = []
        for node in (tree.body if tree else []):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(
                node, (ast.AnnAssign, ast.AugAssign)) else []
            if any(isinstance(t, ast.Name) and t.id == "urlpatterns" for t in targets) and node.value is not None:
                if isinstance(node.value, (ast.List, ast.Tuple)):
                    calls += [e for e in node.value.elts if isinstance(e, ast.Call)]
        return calls

    included: set[str] = set()
    routes: list[Route] = []

    def walk(path: str, prefix: str, seen: frozenset) -> None:
        if path in seen:
            return
        for call in patterns(path):
            name = dotted(call.func).rsplit(".", 1)[-1]
            if name not in ("path", "re_path", "url") or not call.args:
                continue
            route = literal(call.args[0])
            route = route if isinstance(route, str) else source(call.args[0])
            view = call.args[1] if len(call.args) > 1 else keyword(call, "view")
            if isinstance(view, ast.Call) and dotted(view.func).rsplit(".", 1)[-1] == "include" and view.args:
                target = literal(view.args[0])
                target = target[0] if isinstance(target, (list, tuple)) and target else target
                child = by_module.get(target) if isinstance(target, str) else None
                if child:
                    included.add(child)
                    walk(child, prefix + route, seen | {path})
                continue
            routes.append(Route("ANY", "/" + (prefix + route).lstrip("/^").rstrip("$"), source(view, 80),
                                path, call.lineno, "", "django"))

    roots = [root_conf] if root_conf else None
    if roots is None:
        for path in urlconfs:                       # who includes whom
            walk(path, "", frozenset())
        routes.clear()
        roots = [p for p in urlconfs if p not in included]
    for path in roots:
        walk(path, "", frozenset())
    return routes


def find_routes(trees: Trees) -> list[Route]:
    routes = _fastapi_flask_routes(trees) + _django_routes(trees)
    unique = {(r.method, r.path, r.handler): r for r in routes}
    return sorted(unique.values(), key=lambda r: (r.path, r.method))
