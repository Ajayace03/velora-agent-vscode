"""G5: deep docs (one more AI call) and the fact check of everything it writes."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import FakeProvider, smart_responder

from velora import llm
from velora.analysis import analyze_project
from velora.facts import build_fact_sheet
from velora.generate import GenerateOptions
from velora.generate.deepdocs import DeepDocs, build_prompt, fact_check, known_names, unknown_names
from velora.pipeline import RunOptions, run_pipeline

CORPUS = Path(__file__).resolve().parents[2] / "corpus"


class FactCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.analysis = analyze_project(CORPUS / "fastapi_service")
        cls.sheet = build_fact_sheet(CORPUS / "fastapi_service", cls.analysis)
        cls.known = known_names(cls.sheet, cls.analysis)

    def check(self, text):
        return unknown_names(text, self.known)

    def test_real_names_pass(self):
        for text in ("The app module wires routers_users and routers_items into FastAPI.",
                     "Requests to /users/ are handled by list_users, which returns User objects.",
                     "Settings come from PAGE_LIMIT and DATABASE_URL, read in settings.py and database.py.",
                     "Start it with `uvicorn app:app --reload` and open /docs, e.g. in a browser.",
                     "Each request opens a session through get_session() from the database module."):
            self.assertEqual(self.check(text), [], text)

    def test_invented_names_are_caught(self):
        self.assertEqual(sorted(self.check("The OrderService class in services/orders.py calls get_redis_client.")),
                         ["OrderService", "get_redis_client", "services/orders.py"])
        self.assertEqual(self.check("Authentication runs in auth_middleware before /admin/ routes."),
                         ["auth_middleware", "/admin/"])          # /admin/ is Django's, not FastAPI's
        self.assertEqual(self.check("Run `uvicorn app:application`."), ["application"])
        self.assertEqual(self.check("Set `REDIS_URL` first."), ["REDIS_URL"])

    def test_fact_check_drops_sentences_folders_and_modules(self):
        answer = DeepDocs(
            architecture="The app module mounts both routers. The OrderService caches results in Redis via "
                         "cache_client. Settings are read from PAGE_LIMIT.",
            folder_guides=[{"folder": ".", "guide": "Everything lives at the root. It uses get_session."},
                           {"folder": "services", "guide": "Business logic."}],
            module_summaries=[{"module": "routers_users", "summary": "Defines list_users."},
                              {"module": "billing", "summary": "Charges cards."},
                              {"module": "models", "summary": "Defines User and Item, plus UserSchema."}],
            getting_started="Start with app.py.")
        checked = fact_check(answer, self.sheet, self.analysis)
        self.assertEqual(checked.architecture, "The app module mounts both routers. Settings are read from PAGE_LIMIT.")
        self.assertEqual(checked.folder_guides, {".": "Everything lives at the root. It uses get_session."})
        self.assertEqual(checked.module_summaries, {"routers_users": "Defines list_users."})   # models' was dropped
        self.assertEqual(checked.getting_started, "Start with app.py.")
        self.assertEqual(len(checked.dropped), 4)
        self.assertTrue(any("OrderService" in d for d in checked.dropped))
        self.assertTrue(any("unknown folder 'services'" in d for d in checked.dropped))
        self.assertTrue(any("unknown module 'billing'" in d for d in checked.dropped))

    def test_prompt_is_compact_facts_only(self):
        prompt = build_prompt(self.sheet, self.analysis, "fastapi_service")
        self.assertLessEqual(len(prompt), 6000)
        self.assertIn("ENDPOINTS: GET /items/; GET /users/", prompt)
        self.assertIn("KEY MODULES (module | defines | doc):", prompt)
        self.assertIn("routers_users | list_users", prompt)
        self.assertNotIn("return [User(name='a')]", prompt)        # never file contents


def deep_responder(prompt, schema):
    if getattr(schema, "__name__", "") == "DeepDocs":
        return {"architecture": "Requests reach FastAPI through the app module, which includes the routers. "
                                "The OrderService class keeps carts in Redis via get_redis_client.",
                "folder_guides": [{"folder": "src/fastapi_service", "guide": "Holds the service code. The routers "
                                                                            "call get_session from the database module."},
                                  {"folder": "src/fastapi_service/payments", "guide": "Takes payments."}],
                "module_summaries": [{"module": "fastapi_service.database",
                                      "summary": "Reads DATABASE_URL and provides get_session."}],
                "getting_started": "Read app.py first, then routers_users.py."}
    return smart_responder(prompt, schema)


class PipelineTests(unittest.TestCase):
    def run_corpus(self, provider, deep=True):
        llm.configure(provider)
        self.addCleanup(llm.configure, None)
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        shutil.copytree(CORPUS / "fastapi_service", Path(tmp) / "fastapi_service")
        with mock.patch.dict(os.environ, {"GOOGLE_API_KEY": ""}):
            result = run_pipeline(RunOptions(project_path=str(Path(tmp) / "fastapi_service"), persona="Developer",
                                             pain_points="x", use_cases="y", work_dir=str(Path(tmp) / "work"),
                                             offline=provider is None, max_tokens=0),
                                  lambda e: None, verify={"typeChecker": "off"},
                                  generate=GenerateOptions.from_dict({"deepDocs": deep}))
        return result, Path(result["outputPath"])

    def test_deep_docs_written_and_fact_checked(self):
        provider = FakeProvider(deep_responder)
        result, out = self.run_corpus(provider)
        architecture = (out / "docs/ARCHITECTURE.md").read_text(encoding="utf-8")
        self.assertIn("Requests reach FastAPI through the app module, which includes the routers.", architecture)
        self.assertNotIn("OrderService", architecture)               # invented: removed
        self.assertNotIn("payments", architecture)                   # unknown folder: removed
        self.assertIn("### `src/fastapi_service/`", architecture)
        self.assertIn("```mermaid", architecture)
        readme = (out / "README.md").read_text(encoding="utf-8")
        self.assertIn("[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)", readme)
        self.assertIn("| `src/fastapi_service/` | Holds the service code. |", readme)
        reference = (out / "docs/reference/fastapi_service.md").read_text(encoding="utf-8")
        self.assertIn("> Reads DATABASE_URL and provides get_session. _(AI-written, fact-checked)_", reference)
        init = (out / "src/fastapi_service/__init__.py").read_text(encoding="utf-8")
        self.assertTrue(init.startswith('"""Holds the service code.'))
        schemas = [getattr(c["schema"], "__name__", "") for c in provider.calls]
        self.assertEqual(schemas.count("DeepDocs"), 1)
        self.assertTrue(result["verification"]["passed"])

    def test_standard_depth_and_offline_make_no_architecture_doc(self):
        provider = FakeProvider(deep_responder)
        _, out = self.run_corpus(provider, deep=False)
        self.assertFalse((out / "docs/ARCHITECTURE.md").exists())
        self.assertNotIn("DeepDocs", [getattr(c["schema"], "__name__", "") for c in provider.calls])
        _, out = self.run_corpus(None, deep=True)                     # offline: skipped, no error
        self.assertFalse((out / "docs/ARCHITECTURE.md").exists())


if __name__ == "__main__":
    unittest.main()
