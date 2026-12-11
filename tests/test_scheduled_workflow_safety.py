"""Regresiones de seguridad para el workflow programado de producción."""

from pathlib import Path
import unittest


WORKFLOW = Path(".github/workflows/run-bot.yml").read_text(encoding="utf-8")
MANUAL_WORKFLOW = Path(".github/workflows/run-bot-once.yml").read_text(encoding="utf-8")


class ScheduledWorkflowSafetyTests(unittest.TestCase):
    def test_schedule_runs_every_fifteen_minutes(self):
        self.assertIn('cron: "*/15 * * * *"', WORKFLOW)

    def test_production_schedule_is_disabled_without_explicit_variable(self):
        self.assertIn(
            "vars.ENABLE_PRODUCTION_SCHEDULE == 'true'",
            WORKFLOW,
        )
        self.assertIn("github.ref == 'refs/heads/main'", WORKFLOW)

    def test_each_invocation_runs_exactly_one_bot_cycle(self):
        self.assertEqual(WORKFLOW.count("run: python bot.py"), 1)
        self.assertIn("timeout-minutes: 45", WORKFLOW)
        self.assertNotIn("DURACION_MAX", WORKFLOW)

    def test_state_persistence_runs_even_after_bot_failure(self):
        self.assertIn("if: always()", WORKFLOW)
        self.assertIn("git push origin HEAD:main", WORKFLOW)
        self.assertIn("for intento in 1 2 3", WORKFLOW)


    def test_preflight_uses_the_real_releases_schema(self):
        self.assertIn('releases.get("albums")', WORKFLOW)
        self.assertIn("len(releases['albums'])", WORKFLOW)
        self.assertNotIn("album_cache", WORKFLOW)

    def test_each_cycle_refreshes_latest_persisted_state_before_bot(self):
        self.assertLess(
            WORKFLOW.index("run: git pull --ff-only origin main"),
            WORKFLOW.index("run: python bot.py"),
        )

    def test_manual_workflow_uses_same_state_sync_and_lock(self):
        self.assertIn("git pull --ff-only origin main", MANUAL_WORKFLOW)
        self.assertIn("group: cubaton-music-bot", MANUAL_WORKFLOW)
        self.assertIn("cancel-in-progress: false", MANUAL_WORKFLOW)
        self.assertIn('"sending", "sent", "failed", "unknown"', MANUAL_WORKFLOW)

    def test_uses_same_production_concurrency_group(self):
        self.assertIn("group: cubaton-music-bot", WORKFLOW)
        self.assertIn("cancel-in-progress: false", WORKFLOW)


if __name__ == "__main__":
    unittest.main()
