"""Tests for the token-minimal AI planner, the token budget and the estimate."""
import tempfile
import unittest
from pathlib import Path

from helpers import FakeProvider, smart_responder, write_files

from velora import llm
from velora.ai_planner import GroupPlan, _clean_folder, ai_plan, assignments_from, build_plan_request
from velora.analysis import analyze_project
from velora.estimate import estimate_run
from velora.planner import prepare_layout
from velora.providers.base import ProviderError

SECRET = "TOP_SECRET_BODY_MARKER"


def big_project(root: Path, clusters: int, per_cluster: int) -> None:
    """Clusters of modules that import each other; bodies contain a marker that must never be sent."""
    files = {}
    for c in range(clusters):
        for i in range(per_cluster):
            imp = f"import c{c}_m{i - 1}\n" if i else ""
            files[f"c{c}_m{i}.py"] = (f'"""Module {c}-{i} {SECRET}."""\n{imp}'
                                      f'VALUE = "{SECRET}"\n\ndef work_{c}_{i}():\n    return VALUE\n')
    write_files(root, files)


class TempProject(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "proj"
        self.provider = FakeProvider(smart_responder)
        llm.configure(self.provider)
        llm.reset_usage()

    def tearDown(self):
        llm.configure(None)
        llm.reset_usage()
        self._tmp.cleanup()

    def layout(self, persona="Developer"):
        analysis = analyze_project(self.root)
        return analysis, prepare_layout(analysis, persona, self.root)


class PromptTests(TempProject):
    def test_prompt_lists_groups_never_contents(self):
        big_project(self.root, clusters=3, per_cluster=3)
        analysis, layout = self.layout()
        request = build_plan_request(analysis, layout, {"use_cases": ["clean layout"]})
        self.assertIsNotNone(request)
        self.assertNotIn(SECRET, request.prompt)
        self.assertRegex(request.prompt, r"(?m)^g1 \| ")
        self.assertIn("GOALS: clean layout", request.prompt)
        self.assertTrue(request.prompt.startswith("You choose the folder layout"))  # fixed, cacheable prefix

    def test_prompt_stays_small_for_large_projects(self):
        big_project(self.root, clusters=140, per_cluster=5)   # 700 modules
        analysis, layout = self.layout()
        request = build_plan_request(analysis, layout, {})
        self.assertLessEqual(len(request.prompt), 8000)
        self.assertLessEqual(llm.estimate_tokens(request.prompt), 2000)

    def test_no_ai_call_when_nothing_to_decide(self):
        write_files(self.root, {f"m{i}.py": "" for i in range(10)})
        for persona in ("Student",):  # flat persona: every module goes to src/
            analysis, layout = self.layout(persona)
            self.assertIsNone(build_plan_request(analysis, layout, {}))
        write_files(self.root / "small", {"a.py": "import b\n", "b.py": ""})
        analysis = analyze_project(self.root / "small")
        layout = prepare_layout(analysis, "Developer", self.root / "small")
        plan, notes = ai_plan(analysis, layout, {})
        self.assertEqual(self.provider.calls, [])
        self.assertEqual(plan.source, "rules")


class AssignmentTests(TempProject):
    def test_clean_folder(self):
        root = "src/pkg"
        self.assertEqual(_clean_folder("Data Loading", root, None), "src/pkg/data_loading")
        self.assertEqual(_clean_folder("src/pkg/models/", root, None), "src/pkg/models")
        self.assertEqual(_clean_folder("../../etc", root, None), "src/pkg/etc")
        self.assertEqual(_clean_folder("/abs/path", root, None), "src/pkg/abs/path")
        self.assertEqual(_clean_folder("a/b/c/d/e", root, None), "src/pkg/a/b")      # max two levels
        self.assertEqual(_clean_folder("scripts", root, "scripts"), "scripts")
        self.assertIsNone(_clean_folder("tests", root, None))
        self.assertEqual(_clean_folder("2fast", root, None), "src/pkg/m_2fast")

    def test_ai_answer_expanded_with_fallbacks(self):
        big_project(self.root, clusters=3, per_cluster=3)
        analysis, layout = self.layout()
        request = build_plan_request(analysis, layout, {})
        answer = GroupPlan(folders=[
            {"folder": "Core Engine", "groups": ["g1", "g99"], "reason": "Main logic."},  # g99 does not exist
            {"folder": "tests", "groups": ["g2"], "reason": "Not allowed."},              # rejected folder
        ])
        assignments = assignments_from(answer, request, layout)
        self.assertEqual(assignments, {"g1": ("src/proj/core_engine", "Main logic.")})

    def test_full_ai_plan_places_every_module(self):
        big_project(self.root, clusters=3, per_cluster=3)
        analysis, layout = self.layout()
        plan, notes = ai_plan(analysis, layout, {})
        self.assertEqual(plan.source, "ai")
        self.assertEqual(len(self.provider.calls), 1)
        self.assertEqual(self.provider.calls[0]["thinking"], "medium")
        self.assertEqual(sorted(plan.file_mapping), sorted(analysis.inventory.paths()))
        self.assertTrue(all(d.startswith("src/proj/feature_") for d in plan.file_mapping.values()))

    def test_missing_groups_use_offline_rules(self):
        big_project(self.root, clusters=3, per_cluster=3)
        self.provider.responder = lambda p, s: {"folders": [{"folder": "one", "groups": ["g1"], "reason": ""}]}
        analysis, layout = self.layout()
        plan, notes = ai_plan(analysis, layout, {})
        self.assertIn("did not place", " ".join(notes))
        self.assertEqual(sorted(plan.file_mapping), sorted(analysis.inventory.paths()))

    def test_file_folder_clash_is_avoided(self):
        big_project(self.root, clusters=2, per_cluster=3)
        write_files(self.root, {"engine.py": ""})
        self.provider.responder = lambda p, s: {"folders": [{"folder": "engine", "groups": ["g1"], "reason": ""}]}
        analysis, layout = self.layout()
        plan, notes = ai_plan(analysis, layout, {})
        dests = set(plan.file_mapping.values())
        self.assertIn("src/proj/engine.py", dests)
        self.assertFalse(any(d.startswith("src/proj/engine/") for d in dests))
        self.assertIn("clash", " ".join(notes))

    def test_unusable_answer_falls_back_to_offline(self):
        # e.g. more folders than the schema allows: the run must continue with the offline plan.
        big_project(self.root, clusters=3, per_cluster=3)
        self.provider.responder = lambda p, s: {"folders": [{"folder": f"f{i}", "groups": ["g1"]} for i in range(500)]}
        analysis, layout = self.layout()
        plan, notes = ai_plan(analysis, layout, {})
        self.assertEqual(plan.source, "offline")
        self.assertIn("could not be used", notes[0])
        self.assertEqual(sorted(plan.file_mapping), sorted(analysis.inventory.paths()))

    def test_provider_failure_falls_back_to_offline(self):
        big_project(self.root, clusters=3, per_cluster=3)

        def fail(prompt, schema):
            raise ProviderError("Gemini rejected the API key.")
        self.provider.responder = fail
        analysis, layout = self.layout()
        plan, notes = ai_plan(analysis, layout, {})
        self.assertEqual(plan.source, "offline")
        self.assertIn("API key", notes[0])


class BudgetTests(TempProject):
    def test_call_over_budget_is_skipped_and_recorded(self):
        big_project(self.root, clusters=3, per_cluster=3)
        llm.reset_usage(limit=100)
        analysis, layout = self.layout()
        plan, notes = ai_plan(analysis, layout, {})
        self.assertEqual(self.provider.calls, [])
        self.assertEqual(plan.source, "offline")
        self.assertEqual(len(llm.skipped), 1)
        self.assertIn("Structure planning", llm.skipped[0])

    def test_estimate_matches_what_is_sent(self):
        big_project(self.root, clusters=3, per_cluster=3)
        estimate = estimate_run(self.root, "Developer", [], [])
        self.assertEqual(estimate["aiCalls"], 2)
        analysis, layout = self.layout()
        ai_plan(analysis, layout, {"pain_points": {"Pain points": []}, "use_cases": []})
        sent = llm.estimate_tokens(self.provider.calls[0]["prompt"])
        self.assertGreaterEqual(estimate["plan"], sent)                 # covers the prompt...
        self.assertLessEqual(estimate["plan"], sent + 2500)            # ...plus a bounded output allowance
        self.assertEqual(estimate_run(self.root, "Developer", [], [], offline=True)["total"], 0)


if __name__ == "__main__":
    unittest.main()


class SingleModuleFolderTests(unittest.TestCase):
    """An AI answer that gives every group its own folder (seen with GPT-4o mini on
    fastapi_service) must not create one-module packages."""

    def test_one_folder_per_group_is_flattened(self):
        import os
        import re
        import shutil
        import tempfile
        from unittest import mock

        from velora.pipeline import RunOptions, create_plan

        def every_group_alone(prompt, schema):
            if getattr(schema, "__name__", "") != "GroupPlan":
                return "x"
            ids = re.findall(r"^(g\d+) \|", prompt, flags=re.M)
            return {"folders": [{"folder": f"src/fastapi_service/part_{gid}", "groups": [gid], "reason": "r"}
                                for gid in ids]}

        corpus = Path(__file__).resolve().parents[2] / "corpus"
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"GOOGLE_API_KEY": ""}):
            shutil.copytree(corpus / "fastapi_service", Path(tmp) / "fastapi_service")
            llm.configure(FakeProvider(every_group_alone))
            try:
                plan = create_plan(RunOptions(project_path=str(Path(tmp) / "fastapi_service"), persona="Developer",
                                              pain_points="x", use_cases="y", work_dir=str(Path(tmp) / "work"),
                                              max_tokens=0), lambda e: None)
            finally:
                llm.configure(None)
        folders: dict[str, int] = {}
        for dst in plan["fileMapping"].values():
            if dst.endswith(".py") and dst.startswith("src/fastapi_service/part_"):
                folders[dst.rsplit("/", 1)[0]] = folders.get(dst.rsplit("/", 1)[0], 0) + 1
        self.assertTrue(all(n >= 2 for n in folders.values()), folders)
        self.assertTrue(any("single-module" in note for note in plan["notes"]), plan["notes"])
