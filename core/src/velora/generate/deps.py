"""Dependencies from the code's imports, found locally (replaces pipreqs).

Third-party imports come from the project analysis (Python files) and notebook code
cells. Import names are mapped to distribution names with, in order:
1. the project's own environment (.venv/venv/env), which also gives exact versions;
2. a table of well-known names that differ (`sklearn` -> `scikit-learn`);
3. the import name itself.
Imports used only by tests become development dependencies.
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from velora.analysis import ProjectAnalysis

# Import name -> distribution name, where they differ.
IMPORT_TO_DIST = {
    "sklearn": "scikit-learn", "skimage": "scikit-image", "cv2": "opencv-python", "PIL": "Pillow",
    "yaml": "PyYAML", "bs4": "beautifulsoup4", "dotenv": "python-dotenv", "dateutil": "python-dateutil",
    "jwt": "PyJWT", "Crypto": "pycryptodome", "attr": "attrs", "serial": "pyserial", "usb": "pyusb",
    "magic": "python-magic", "docx": "python-docx", "pptx": "python-pptx", "fitz": "PyMuPDF",
    "telegram": "python-telegram-bot", "discord": "discord.py", "OpenSSL": "pyOpenSSL",
    "MySQLdb": "mysqlclient", "zmq": "pyzmq", "win32api": "pywin32", "win32con": "pywin32",
    "Levenshtein": "python-Levenshtein", "websocket": "websocket-client", "slugify": "python-slugify",
    "jose": "python-jose", "multipart": "python-multipart", "git": "GitPython", "kafka": "kafka-python",
    "ldap": "python-ldap", "faiss": "faiss-cpu", "sentence_transformers": "sentence-transformers",
    "dns": "dnspython", "Bio": "biopython", "nacl": "PyNaCl", "gi": "PyGObject", "wx": "wxPython",
    "pkg_resources": "setuptools", "markdown": "Markdown", "flask_sqlalchemy": "Flask-SQLAlchemy",
    "flask_cors": "Flask-Cors", "flask_login": "Flask-Login", "flask_migrate": "Flask-Migrate",
    "flask_wtf": "Flask-WTF", "rest_framework": "djangorestframework", "corsheaders": "django-cors-headers",
    "psycopg2": "psycopg2-binary", "sqlalchemy": "SQLAlchemy", "lxml": "lxml", "xgboost": "xgboost",
    "tensorflow": "tensorflow", "torch": "torch", "umap": "umap-learn", "hdbscan": "hdbscan",
    "pydantic_settings": "pydantic-settings", "googleapiclient": "google-api-python-client",
    "jinja2": "Jinja2", "mpl_toolkits": "matplotlib", "pyarrow": "pyarrow", "tqdm": "tqdm",
    "speech_recognition": "SpeechRecognition", "pygame": "pygame", "ruamel": "ruamel.yaml",
    "smart_open": "smart-open", "editdistance": "editdistance", "Cython": "Cython",
}
# Namespace packages: the distribution depends on the second part of the import.
GOOGLE = {"protobuf": "protobuf", "genai": "google-genai", "generativeai": "google-generativeai",
          "auth": "google-auth", "oauth2": "google-auth", "api_core": "google-api-core"}
DEV_TOOLS = ("pytest", "ruff", "import-linter", "pre-commit")

_ENV_SCRIPT = r'''
import json, sys
from importlib import metadata
names = json.loads(sys.argv[1])
found = {}
dists = metadata.packages_distributions()
for name in names:
    for dist in dists.get(name.split(".")[0], []):
        try:
            found[name] = [dist, metadata.version(dist)]
            break
        except metadata.PackageNotFoundError:
            pass
print(json.dumps(found))
'''


@dataclass
class Dependencies:
    runtime: list[str] = field(default_factory=list)   # requirement strings, e.g. "pandas==2.3.1"
    dev: list[str] = field(default_factory=list)
    imports: dict[str, str] = field(default_factory=dict)   # import name -> distribution
    pinned_from: str | None = None                          # interpreter used for versions


def _is_test(path: str) -> bool:
    leaf = path.rsplit("/", 1)[-1]
    return leaf.startswith("test_") or leaf.endswith("_test.py") or leaf == "conftest.py" or \
        "tests" in path.split("/")[:-1] or "test" in path.split("/")[:-1]


def _import_key(module: str) -> str:
    """The name that decides the distribution: `google.cloud.storage` -> 'google.cloud.storage'
    (namespace packages keep their meaningful parts), anything else its top-level name."""
    parts = module.split(".")
    if parts[0] == "google" and len(parts) > 1:
        return ".".join(parts[:3] if parts[1] == "cloud" and len(parts) > 2 else parts[:2])
    if parts[0] == "azure" and len(parts) > 1:
        return ".".join(parts[:3] if len(parts) > 2 else parts[:2])
    return parts[0]


def dist_for_import(key: str) -> str:
    parts = key.split(".")
    if parts[0] == "google" and len(parts) > 1:
        if parts[1] == "cloud" and len(parts) > 2:
            return f"google-cloud-{parts[2].replace('_', '-')}"
        return GOOGLE.get(parts[1], f"google-{parts[1].replace('_', '-')}")
    if parts[0] == "azure" and len(parts) > 1:
        return "-".join(p.replace("_", "-") for p in parts)
    return IMPORT_TO_DIST.get(key, key.replace("_", "-"))


def _notebook_imports(path: Path) -> set[str]:
    try:
        notebook = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return set()
    found = set()
    for cell in notebook.get("cells", []):
        if cell.get("cell_type") != "code":
            continue
        source = cell.get("source", "")
        code = "".join(source) if isinstance(source, list) else source
        code = "\n".join("" if line.lstrip().startswith(("%", "!", "?")) else line for line in code.split("\n"))
        try:
            tree = ast.parse(code)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                found.add(node.module)
    return found


def third_party_imports(analysis: ProjectAnalysis) -> tuple[set[str], set[str]]:
    """(runtime import keys, test-only import keys)."""
    runtime, tests = set(), set()
    for path, facts in analysis.modules.items():
        for ref in facts.imports:
            if ref.level or not ref.module or ref.module.split(".")[0] not in analysis.third_party:
                continue
            (tests if _is_test(path) else runtime).add(_import_key(ref.module))
    internal = analysis.index.top_level if analysis.index else set()
    from velora.analysis import _STDLIB  # the same stdlib list the analysis uses
    for notebook in analysis.inventory.paths("notebook"):
        for module in _notebook_imports(analysis.root / notebook):
            top = module.split(".")[0]
            if top and top not in _STDLIB and top not in internal:
                runtime.add(_import_key(module))
    return runtime, tests - runtime


def _from_environment(keys: list[str], python: str | None) -> dict[str, tuple[str, str]]:
    if not python or not keys:
        return {}
    try:
        result = subprocess.run([python, "-c", _ENV_SCRIPT, json.dumps(keys)], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL)
        return {k: (v[0], v[1]) for k, v in json.loads(result.stdout or "{}").items()}
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, ValueError, IndexError):
        return {}


def _normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def detect_dependencies(analysis: ProjectAnalysis, project_python: str | None = None) -> Dependencies:
    """Dependencies of the analysed project. `project_python`: the project's own
    interpreter (gives exact distribution names and versions); None to skip it."""
    runtime_keys, test_keys = third_party_imports(analysis)
    keys = sorted(runtime_keys | test_keys)
    installed = _from_environment(keys, project_python)
    deps = Dependencies(pinned_from=project_python if installed else None)
    seen: dict[str, str] = {}
    for key in keys:
        dist, version = installed.get(key, (dist_for_import(key), None))
        deps.imports[key] = dist
        requirement = f"{dist}=={version}" if version else dist
        bucket = deps.runtime if key in runtime_keys else deps.dev
        if _normalized(dist) in seen:
            continue
        seen[_normalized(dist)] = requirement
        bucket.append(requirement)
    have = {_normalized(re.split(r"[<>=!~\[ ;@]", r, maxsplit=1)[0]) for r in deps.runtime + deps.dev}
    deps.dev += [tool for tool in DEV_TOOLS if _normalized(tool) not in have]
    deps.runtime.sort(key=str.lower)
    deps.dev.sort(key=str.lower)
    return deps


def read_requirements(path: Path) -> list[str]:
    """Requirement lines of a requirements.txt (no comments, options or includes)."""
    if not path.exists():
        return []
    lines = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.split(" #", 1)[0].strip()
        if line and not line.startswith(("#", "-")) and "://" not in line.split("@", 1)[0]:
            lines.append(line)
    return lines
