"""Déploiement automatique par tag (scripts/auto_update.py, doc/exploitation.md, « Déploiement automatique par tag »).

Décisions testées sur de vrais dépôts Git temporaires (un dépôt « origin » nu, un clone
qui joue le serveur) et sur des réponses de l'API GitHub au format réel.
"""

import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.auto_update import (
    Decision,
    Git,
    ci_status,
    decide,
    github_repository,
    in_quiet_window,
    latest_tag,
    process,
    tag_version,
)

# Réponse réelle de GET /repos/<propriétaire>/<dépôt>/commits/<sha>/check-runs (10/12/2026),
# réduite aux champs lus.
REAL_CHECK_RUNS = {
    "total_count": 3,
    "check_runs": [
        {"id": 149295001909, "name": "Tests Python 3.10", "status": "completed", "conclusion": "success",
         "started_at": "2026-12-10T15:57:52Z", "app": {"slug": "github-actions"}},
        {"id": 149295001705, "name": "Tests Python 3.14", "status": "completed", "conclusion": "success",
         "started_at": "2026-12-10T15:57:52Z", "app": {"slug": "github-actions"}},
        {"id": 149295001230, "name": "Frontend (lint, typecheck, build)", "status": "completed",
         "conclusion": "success", "started_at": "2026-12-10T15:57:52Z", "app": {"slug": "github-actions"}},
    ],
}
# Hors des créneaux 05:15-06:30 et 11:45-12:15 (heure de Paris).
AFTERNOON = datetime(2026, 12, 11, 14, 0, tzinfo=timezone.utc)


def run(arguments, cwd):
    return subprocess.run(arguments, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class Repositories:
    """« origin » nu, un poste qui publie (work) et le dépôt du serveur (server)."""

    def __init__(self, root: Path):
        self.root = root
        self.origin = root / "origin.git"
        self.work = root / "work"
        self.server = root / "server"
        run(["git", "init", "--bare", "-b", "main", str(self.origin)], root)
        run(["git", "clone", str(self.origin), str(self.work)], root)
        for key, value in (("user.email", "test@example.invalid"), ("user.name", "Test")):
            run(["git", "config", key, value], self.work)
        self.commit("README", "v1\n")
        self.push("HEAD:main")
        run(["git", "clone", str(self.origin), str(self.server)], root)

    def commit(self, path: str, content: str) -> str:
        target = self.work / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        run(["git", "add", path], self.work)
        run(["git", "commit", "-m", f"modifie {path}"], self.work)
        return run(["git", "rev-parse", "HEAD"], self.work)

    def tag(self, name: str) -> None:
        run(["git", "tag", name], self.work)

    def push(self, *refs: str) -> None:
        run(["git", "push", "origin", *refs], self.work)


class TagTests(unittest.TestCase):
    def test_tag_format_and_order(self):
        self.assertEqual(tag_version("v2026.12.11"), (2026, 12, 11, 1))
        self.assertEqual(tag_version("v2026.12.11.2"), (2026, 12, 11, 2))
        for invalid in ("v2026.12.9", "v2026.13.01", "v2026.02.30", "2026.12.11", "v2026.12.11.0",
                        "v2026.12.11-rc1", "v1.2.3"):
            with self.subTest(invalid):
                self.assertIsNone(tag_version(invalid))
        self.assertEqual(
            latest_tag(["v2026.12.11", "v2026.12.11.10", "v2026.12.11.2", "v2026.12.09", "v9.9.9"]),
            "v2026.12.11.10",
        )
        self.assertEqual(latest_tag(["v2027.01.02", "v2026.12.31.3"]), "v2027.01.02")
        self.assertIsNone(latest_tag(["v1.0.0"]))

    def test_github_repository_from_remote(self):
        expected = ("proprietaire", "tcl-fiability-time")
        self.assertEqual(github_repository("https://github.com/proprietaire/tcl-fiability-time.git"), expected)
        self.assertEqual(github_repository("https://github.com/proprietaire/tcl-fiability-time"), expected)
        self.assertEqual(github_repository("git@github.com:proprietaire/tcl-fiability-time.git"), expected)
        self.assertIsNone(github_repository("https://gitlab.com/proprietaire/tcl-fiability-time.git"))

    def test_quiet_window_in_paris_time(self):
        # 05:15-06:30 et 11:45-12:15 à Paris = 04:15-05:30 et 10:45-11:15 UTC en hiver.
        self.assertTrue(in_quiet_window(datetime(2026, 12, 11, 4, 15, tzinfo=timezone.utc)))
        self.assertTrue(in_quiet_window(datetime(2026, 12, 11, 5, 29, tzinfo=timezone.utc)))
        self.assertFalse(in_quiet_window(datetime(2026, 12, 11, 5, 30, tzinfo=timezone.utc)))
        self.assertFalse(in_quiet_window(datetime(2026, 12, 11, 4, 14, tzinfo=timezone.utc)))
        self.assertTrue(in_quiet_window(datetime(2026, 12, 11, 10, 45, tzinfo=timezone.utc)))
        self.assertFalse(in_quiet_window(datetime(2026, 12, 11, 11, 15, tzinfo=timezone.utc)))
        # L'ancien créneau de 09:00 ne bloque plus.
        self.assertFalse(in_quiet_window(datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)))
        # 05:15-06:30 à Paris = 03:15-04:30 UTC en été.
        self.assertTrue(in_quiet_window(datetime(2026, 7, 1, 3, 15, tzinfo=timezone.utc)))
        self.assertFalse(in_quiet_window(datetime(2026, 7, 1, 4, 30, tzinfo=timezone.utc)))

    def test_quiet_windows_cover_the_aggregation_and_backup_timers(self):
        """Chaque déclenchement de l'agrégation et de la sauvegarde tombe dans un créneau."""
        from zoneinfo import ZoneInfo

        deployment = Path(__file__).resolve().parent.parent / "deployment"
        for timer in ("tcl-aggregate.timer", "tcl-db-backup.timer"):
            schedules = [line.split()[-1] for line in (deployment / timer).read_text().splitlines()
                         if line.startswith("OnCalendar=")]
            self.assertTrue(schedules, timer)
            for schedule in schedules:
                hour, minute, _ = (int(part) for part in schedule.split(":"))
                moment = datetime(2026, 12, 11, hour, minute, tzinfo=ZoneInfo("Europe/Paris"))
                with self.subTest(timer=timer, schedule=schedule):
                    self.assertTrue(in_quiet_window(moment))


class CiStatusTests(unittest.TestCase):
    def test_real_successful_run(self):
        self.assertEqual(ci_status(REAL_CHECK_RUNS), "success")

    def test_no_check_yet_or_running_is_pending(self):
        self.assertEqual(ci_status({"total_count": 0, "check_runs": []}), "pending")
        running = {"check_runs": [dict(REAL_CHECK_RUNS["check_runs"][0], status="in_progress", conclusion=None)]
                   + REAL_CHECK_RUNS["check_runs"][1:]}
        self.assertEqual(ci_status(running), "pending")

    def test_any_failure_refuses(self):
        failed = {"check_runs": [dict(REAL_CHECK_RUNS["check_runs"][0], conclusion="failure")]
                  + REAL_CHECK_RUNS["check_runs"][1:]}
        self.assertEqual(ci_status(failed), "failure")

    def test_only_the_latest_run_of_each_check_counts(self):
        # Push de main annulé puis tag réussi sur le même commit : la dernière exécution compte.
        first = dict(REAL_CHECK_RUNS["check_runs"][0], id=1, conclusion="cancelled")
        runs = {"check_runs": [first] + REAL_CHECK_RUNS["check_runs"]}
        self.assertEqual(ci_status(runs), "success")


class DecideTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.repos = Repositories(Path(self.directory.name))
        self.git = Git(self.repos.server)

    def tearDown(self):
        self.directory.cleanup()

    def decide(self, ci="success", busy=False, now=AFTERNOON) -> Decision:
        return decide(self.git, lambda sha: ci, lambda: busy, now)

    def publish(self, path="scripts/exemple.py", tag="v2026.12.11") -> str:
        sha = self.repos.commit(path, "nouveau\n")
        self.repos.tag(tag)
        self.repos.push("HEAD:main", tag)
        return sha

    def test_new_tag_on_main_with_successful_ci_is_deployed(self):
        sha = self.publish()
        decision = self.decide()
        self.assertEqual((decision.action, decision.tag, decision.sha), ("deploy", "v2026.12.11", sha))
        self.assertEqual(decision.changed, ("scripts/exemple.py",))

    def test_nothing_without_tag_or_once_deployed(self):
        self.assertEqual(self.decide().action, "nothing")
        sha = self.publish()
        run(["git", "fetch", "--tags", "origin"], self.repos.server)
        run(["git", "merge", "--ff-only", sha], self.repos.server)
        self.assertEqual(self.decide().action, "nothing")

    def test_unreachable_origin_is_retried_without_failing(self):
        self.publish()
        run(["git", "remote", "set-url", "origin", str(self.repos.root / "absent.git")], self.repos.server)
        decision = self.decide()
        self.assertEqual(decision.action, "nothing")
        self.assertIn("git fetch impossible", decision.reason)

    def test_run_sh_change_is_applied_but_unit_or_install_change_is_refused(self):
        self.publish("deployment/run.sh", "v2026.12.11")
        self.assertEqual(self.decide().action, "deploy")
        self.publish("deployment/tcl-collect.service", "v2026.12.11.2")
        decision = self.decide()
        self.assertEqual(decision.action, "refuse")
        self.assertIn("sudo make install-units", decision.reason)
        self.assertIn("deployment/tcl-collect.service", decision.reason)

    def test_tag_outside_main_is_refused(self):
        run(["git", "checkout", "-b", "essai"], self.repos.work)
        self.repos.commit("scripts/essai.py", "essai\n")
        self.repos.tag("v2026.12.11")
        self.repos.push("essai", "v2026.12.11")
        decision = self.decide()
        self.assertEqual(decision.action, "refuse")
        self.assertIn("n'est pas sur main", decision.reason)

    def test_diverged_server_is_refused(self):
        run(["git", "config", "user.email", "test@example.invalid"], self.repos.server)
        run(["git", "config", "user.name", "Test"], self.repos.server)
        (self.repos.server / "local.txt").write_text("local\n")
        run(["git", "add", "local.txt"], self.repos.server)
        run(["git", "commit", "-m", "local"], self.repos.server)
        self.publish()
        decision = self.decide()
        self.assertEqual(decision.action, "refuse")
        self.assertIn("divergent", decision.reason)

    def test_ci_failure_refuses_and_running_ci_waits(self):
        self.publish()
        self.assertEqual(self.decide(ci="failure").action, "refuse")
        self.assertEqual(self.decide(ci="pending").action, "wait")

    def test_waits_for_running_calculation_and_quiet_window(self):
        self.publish()
        self.assertEqual(self.decide(busy=True).reason, "agrégation ou recalcul en cours")
        morning = datetime(2026, 12, 11, 4, 30, tzinfo=timezone.utc)  # 05:30 à Paris
        self.assertEqual(self.decide(now=morning).action, "wait")


class ProcessTests(unittest.TestCase):
    """Courriels : un par tag et par résultat ; pas de nouvel essai après un refus ou un échec."""

    def setUp(self):
        self.mails = []
        self.applied = []

    def notify(self, subject, body):
        self.mails.append((subject, body))

    def apply(self, succeeded=True):
        def apply(tag):
            self.applied.append(tag)
            return succeeded, "Fichiers modifiés :\n  scripts/exemple.py\n"
        return apply

    def test_deployment_success_and_failure_are_mailed_once(self):
        decision = Decision("deploy", "v2026.12.11", "a" * 40, "", ("scripts/exemple.py",))
        state = process(decision, {}, AFTERNOON, self.apply(), self.notify)
        self.assertEqual(state["result"], "deployed")
        self.assertEqual(self.mails[0][0], "v2026.12.11 déployé")
        self.assertIn("scripts/exemple.py", self.mails[0][1])

        failed = process(Decision("deploy", "v2026.12.12", "b" * 40), {}, AFTERNOON, self.apply(False), self.notify)
        self.assertEqual(failed["result"], "failed")
        self.assertEqual(self.mails[1][0], "Échec du déploiement de v2026.12.12")
        # Pas de nouvel essai du tag en échec au cycle suivant.
        again = process(Decision("deploy", "v2026.12.12", "b" * 40), failed, AFTERNOON, self.apply(), self.notify)
        self.assertIs(again, failed)
        self.assertEqual(self.applied, ["v2026.12.11", "v2026.12.12"])
        self.assertEqual(len(self.mails), 2)

    def test_refusal_is_mailed_once(self):
        decision = Decision("refuse", "v2026.12.11", "a" * 40, "la CI a échoué pour aaaaaaaaaaaa")
        state = process(decision, {}, AFTERNOON, self.apply(), self.notify)
        state = process(decision, state, AFTERNOON + timedelta(minutes=15), self.apply(), self.notify)
        self.assertEqual(len(self.mails), 1)
        self.assertEqual(self.mails[0][0], "Déploiement de v2026.12.11 refusé")
        self.assertEqual(self.applied, [])

    def test_waiting_is_silent_until_two_hours(self):
        decision = Decision("wait", "v2026.12.11", "a" * 40, "CI en cours ou pas encore lancée")
        state = {}
        for minutes in range(0, 120, 15):
            state = process(decision, state, AFTERNOON + timedelta(minutes=minutes), self.apply(), self.notify)
        self.assertEqual(self.mails, [])
        state = process(decision, state, AFTERNOON + timedelta(minutes=120), self.apply(), self.notify)
        state = process(decision, state, AFTERNOON + timedelta(minutes=135), self.apply(), self.notify)
        self.assertEqual([subject for subject, _ in self.mails],
                         ["Déploiement de v2026.12.11 en attente depuis plus de 2 h"])
        # Une fois la CI passée, le tag est déployé malgré l'attente passée.
        state = process(Decision("deploy", "v2026.12.11", "a" * 40), state, AFTERNOON + timedelta(hours=3),
                        self.apply(), self.notify)
        self.assertEqual(state["result"], "deployed")


if __name__ == "__main__":
    unittest.main()
