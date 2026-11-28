"""G1: the fact sheet (endpoints, CLI, configuration, public API, how to run, pipeline)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import SRC, write_files

from velora.facts import build_fact_sheet

CORPUS = Path(__file__).resolve().parents[2] / "corpus"


class TempCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "proj"

    def tearDown(self):
        self._tmp.cleanup()

    def sheet(self, files, persona=None):
        write_files(self.root, files)
        return build_fact_sheet(self.root, persona=persona)


def routes(sheet):
    return sorted((r.method, r.path, r.handler) for r in sheet.routes)


class RouteTests(TempCase):
    def test_fastapi_routers_prefixes_and_mounts_across_modules(self):
        s = self.sheet({
            "src/shop/__init__.py": "",
            "src/shop/main.py": "from fastapi import FastAPI\nfrom shop.api import users, orders\n"
                                "app = FastAPI()\napp.include_router(users.router, prefix='/api')\n"
                                "app.include_router(orders.router)\n\n@app.get('/health')\ndef health():\n"
                                "    '''Liveness probe.'''\n    return {}\n",
            "src/shop/api/__init__.py": "",
            "src/shop/api/users.py": "from fastapi import APIRouter\nrouter = APIRouter(prefix='/users')\n\n"
                                     "@router.get('/')\ndef list_users():\n    pass\n\n@router.post('/{user_id}')\n"
                                     "async def update(user_id: int):\n    pass\n",
            "src/shop/api/orders.py": "from fastapi import APIRouter\nrouter = APIRouter(prefix='/orders')\n\n"
                                      "@router.api_route('/sync', methods=['GET', 'PUT'])\ndef sync():\n    pass\n",
        })
        self.assertEqual(routes(s), [
            ("GET", "/api/users/", "shop.api.users.list_users"),
            ("GET", "/health", "shop.main.health"),
            ("GET", "/orders/sync", "shop.api.orders.sync"),
            ("POST", "/api/users/{user_id}", "shop.api.users.update"),
            ("PUT", "/orders/sync", "shop.api.orders.sync"),
        ])
        health = next(r for r in s.routes if r.path == "/health")
        self.assertEqual((health.doc, health.framework, health.file), ("Liveness probe.", "fastapi", "src/shop/main.py"))
        self.assertIn("uvicorn shop.main:app --reload", [c.command for c in s.run_commands])
        self.assertIn("web", s.profiles)

    def test_flask_blueprints_and_register_inside_a_function(self):
        s = self.sheet({
            "app.py": "from flask import Flask\nfrom views import bp\nfrom routes import register\n"
                      "app = Flask(__name__)\napp.register_blueprint(bp, url_prefix='/v1')\nregister(app)\n",
            "views.py": "from flask import Blueprint\nbp = Blueprint('v', __name__, url_prefix='/ignored')\n\n"
                        "@bp.route('/items', methods=['GET', 'POST'])\ndef items():\n    pass\n",
            "routes.py": "def register(app):\n    @app.route('/ping')\n    def ping():\n        return 'ok'\n",
        })
        self.assertEqual(routes(s), [("GET", "/ping", "routes.ping"), ("GET", "/v1/items", "views.items"),
                                     ("POST", "/v1/items", "views.items")])
        self.assertIn("flask --app app run --debug", [c.command for c in s.run_commands])

    def test_django_urlpatterns_with_include(self):
        s = self.sheet({
            "manage.py": "if __name__ == '__main__':\n    pass\n",
            "mysite/__init__.py": "", "mysite/settings.py": "ROOT_URLCONF = 'mysite.urls'\n",
            "mysite/urls.py": "from django.urls import include, path\nfrom blog import views\n"
                              "urlpatterns = [path('', views.home), path('blog/', include('blog.urls'))]\n",
            "blog/__init__.py": "", "blog/views.py": "def home(r): pass\ndef post(r, pk): pass\n",
            "blog/urls.py": "from django.urls import path\nfrom . import views\n"
                            "urlpatterns = [path('<int:pk>/', views.post, name='post')]\n",
        })
        self.assertEqual(routes(s), [("ANY", "/", "views.home"), ("ANY", "/blog/<int:pk>/", "views.post")])
        self.assertIn("python manage.py runserver", [c.command for c in s.run_commands])

    def test_corpus_fastapi_service(self):
        s = build_fact_sheet(CORPUS / "fastapi_service")
        self.assertEqual(routes(s), [("GET", "/items/", "routers_items.list_items"),
                                     ("GET", "/users/", "routers_users.list_users")])


class CliTests(TempCase):
    def test_argparse_with_subcommands(self):
        s = self.sheet({"tool.py": (
            "import argparse\n\ndef main():\n    p = argparse.ArgumentParser(description='Builds things.')\n"
            "    p.add_argument('-v', '--verbose', action='store_true', help='More output')\n"
            "    sub = p.add_subparsers(dest='cmd')\n    b = sub.add_parser('build', help='Build it')\n"
            "    b.add_argument('target', help='What to build')\n"
            "    b.add_argument('--jobs', type=int, default=4, choices=[1, 2, 4])\n\n"
            "if __name__ == '__main__':\n    main()\n")})
        by_name = {c.name: c for c in s.cli}
        self.assertEqual(set(by_name), {"", "build"})
        self.assertEqual(by_name[""].help, "Builds things.")
        self.assertEqual([(o.name, o.kind) for o in by_name[""].options], [("--verbose, -v", "flag")])
        build = by_name["build"]
        self.assertEqual(build.help, "Build it")
        self.assertEqual([(o.name, o.kind, o.type, o.default, o.required, o.choices) for o in build.options],
                         [("target", "argument", "", "", True, []), ("--jobs", "option", "int", "4", False, ["1", "2", "4"])])
        self.assertIn("cli", s.profiles)

    def test_click_and_typer(self):
        s = self.sheet({
            "c.py": "import click\n\n@click.group()\ndef cli():\n    pass\n\n@cli.command('sync')\n"
                    "@click.option('--dry-run', is_flag=True, help='Do nothing')\n@click.argument('source')\n"
                    "def sync_cmd(dry_run, source):\n    '''Sync a source.'''\n",
            "t.py": "import typer\napp = typer.Typer()\n\n@app.command()\ndef greet(name: str, count: int = typer.Option(1, help='Times'), loud: bool = False):\n"
                    "    '''Say hello.'''\n",
        })
        by_name = {c.name: c for c in s.cli}
        self.assertEqual(by_name["sync"].framework, "click")
        self.assertEqual(by_name["sync"].help, "Sync a source.")
        self.assertEqual([(o.name, o.kind) for o in by_name["sync"].options],
                         [("--dry-run", "flag"), ("source", "argument")])
        greet = by_name["greet"]
        self.assertEqual([(o.name, o.kind, o.default, o.help) for o in greet.options],
                         [("name", "argument", "", ""), ("--count", "option", "1", "Times"), ("--loud", "flag", "False", "")])


class ConfigTests(TempCase):
    def test_env_vars_with_defaults_and_required(self):
        s = self.sheet({
            "settings.py": "import os\nfrom os import getenv\nURL = os.getenv('DATABASE_URL', 'sqlite:///app.db')\n"
                           "LIMIT = int(os.environ.get('PAGE_LIMIT', 20))\nTOKEN = os.environ['API_TOKEN']\n"
                           "DEBUG = getenv('DEBUG')\nHOME = os.environ.get('HOME_DIR', os.path.expanduser('~'))\n",
            "other.py": "import os\nURL = os.getenv('DATABASE_URL')\n",
        })
        env = {v.name: (v.default, v.required, len(v.used_in)) for v in s.env_vars}
        self.assertEqual(env, {"API_TOKEN": (None, True, 1), "DATABASE_URL": ("sqlite:///app.db", False, 2),
                               "DEBUG": (None, False, 1), "HOME_DIR": ("os.path.expanduser('~')", False, 1),
                               "PAGE_LIMIT": ("20", False, 1)})

    def test_config_files_and_keys(self):
        s = self.sheet({
            "train.py": "import json\nfrom pathlib import Path\nCFG = json.loads(Path('config.json').read_text())\n",
            "config.json": '{"epochs": 3, "lr": 0.1}', "params.yaml": "seed: 1\nmodel:\n  depth: 3\n",
            "settings.toml": "[db]\nurl = 'x'\n", "pyproject.toml": "[project]\nname='x'\n",
        })
        files = {c.path: (c.format, c.keys, c.read_by) for c in s.config_files}
        self.assertEqual(files, {"config.json": ("json", ["epochs", "lr"], ["train.py"]),
                                 "params.yaml": ("yaml", ["seed", "model"], []),
                                 "settings.toml": ("toml", ["db"], [])})


class ApiTests(TempCase):
    def test_signatures_docs_and_all(self):
        s = self.sheet({
            "src/shop/__init__.py": '"""Shop package."""\n',
            "src/shop/billing.py": (
                '"""Billing.\n\nMore text."""\nfrom dataclasses import dataclass\n__all__ = ["Invoice", "total", "TAX"]\n'
                "TAX = 0.2\nSECRET = 1\n\n@dataclass\nclass Invoice(Base):\n    '''An invoice.'''\n    amount: float = 0.0\n"
                "    def pay(self, *, method: str = 'card') -> bool:\n        '''Pay it.'''\n"
                "        raise ValueError('no')\n    def _hidden(self):\n        pass\n\n"
                "def total(items: list[float], /, discount=0, *extra, rounding: int = 2, **opts) -> float:\n"
                "    '''Sum of items.'''\n    return 0.0\n\ndef helper():\n    pass\n"),
        })
        billing = next(m for m in s.api if m.module == "shop.billing")
        self.assertEqual((billing.doc, billing.explicit_all), ("Billing.", True))
        symbols = {sym.name: sym for sym in billing.symbols}
        self.assertEqual(set(symbols), {"Invoice", "total", "TAX"})          # __all__ wins
        self.assertEqual(symbols["total"].signature,
                         "(items: list[float], /, discount=0, *extra, rounding: int = 2, **opts) -> float")
        invoice = symbols["Invoice"]
        self.assertEqual((invoice.bases, invoice.decorators, invoice.doc), (["Base"], ["dataclass"], "An invoice."))
        members = {m.name: m for m in invoice.members}
        self.assertEqual(set(members), {"amount", "pay"})
        self.assertEqual(members["pay"].signature, "(*, method: str = 'card') -> bool")
        self.assertEqual(members["pay"].raises, ["ValueError"])
        self.assertEqual(symbols["TAX"].value, "0.2")
        self.assertIn("library", s.profiles)


class RunningTests(TempCase):
    def test_commands_pipeline_and_profiles(self):
        s = self.sheet({
            "pyproject.toml": "[project]\nname='x'\n[project.scripts]\nshop = 'shop.cli:main'\n",
            "scripts/03_report.py": "import pandas as pd\nif __name__ == '__main__':\n    pass\n",
            "scripts/01_load.py": "if __name__ == '__main__':\n    pass\n",
            "scripts/02_train.py": "if __name__ == '__main__':\n    pass\n",
        }, persona="Researcher")
        self.assertEqual(s.pipeline.steps, ["scripts/01_load.py", "scripts/02_train.py", "scripts/03_report.py"])
        self.assertEqual(s.pipeline.reason, "numbered")
        commands = [c.command for c in s.run_commands]
        self.assertEqual(commands[0], "shop")
        self.assertIn("python scripts/01_load.py", commands)
        self.assertEqual(s.profiles, ["data", "research"])

    def test_pipeline_from_data_flow(self):
        s = self.sheet({
            "make_features.py": "import pandas as pd\nif __name__ == '__main__':\n"
                                "    pd.read_csv('raw.csv').to_parquet('features.parquet')\n",
            "fit.py": "import pandas as pd\nif __name__ == '__main__':\n    df = pd.read_parquet('features.parquet')\n"
                      "    with open('model.bin', 'wb') as f:\n        f.write(b'')\n",
            "score.py": "def run(path='model.bin'):\n    return open(path, 'rb').read()\nif __name__ == '__main__':\n    run()\n",
        })
        self.assertEqual(s.pipeline.steps, ["make_features.py", "fit.py", "score.py"])
        self.assertEqual(s.pipeline.reason, "data flow")
        self.assertEqual(s.pipeline.data["fit.py"], {"reads": ["features.parquet"], "writes": ["model.bin"]})

    def test_cli_command(self):
        result = subprocess.run([sys.executable, "-m", "velora", "facts", "--project-path", str(CORPUS / "data_science"),
                                 "--persona", "Data Scientist"], capture_output=True, text=True, encoding="utf-8",
                                env={**os.environ, "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"})
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["profiles"], ["data"])
        self.assertEqual(data["pipeline"]["steps"], ["train_model.py", "evaluate.py", "plot_results.py"])
        self.assertEqual([v["name"] for v in data["env_vars"]], ["SEED"])
        missing = subprocess.run([sys.executable, "-m", "velora", "facts", "--project-path", str(CORPUS / "nope")],
                                 capture_output=True, text=True, encoding="utf-8",
                                 env={**os.environ, "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"})
        self.assertEqual(missing.returncode, 1)
        self.assertIn("is not a folder", missing.stderr)


if __name__ == "__main__":
    unittest.main()


class PipelineGuardTests(TempCase):
    def test_one_stage_word_is_not_a_pipeline(self):
        s = self.sheet({"main.py": "if __name__ == '__main__':\n    pass\n",
                        "tools/cleanup.py": "if __name__ == '__main__':\n    pass\n",
                        "tools/backup.py": "if __name__ == '__main__':\n    pass\n"})
        self.assertEqual(s.pipeline.steps, [])
