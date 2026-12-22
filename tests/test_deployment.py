"""Unités systemd, lanceur, règle polkit et scripts d'installation (doc/exploitation.md, « Installation sur un serveur »).

Vérifie hors serveur ce qui garantit qu'aucun service ne tourne en root, que seuls la
sauvegarde et la mise à jour ont accès à Docker, et que la règle polkit ne permet que
de démarrer, arrêter et relancer les unités du projet.
"""

import base64
import json
import os
import re
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEPLOYMENT = PROJECT_ROOT / "deployment"
SERVICES = sorted(path.name for path in DEPLOYMENT.glob("*.service"))
TIMERS = sorted(path.name for path in DEPLOYMENT.glob("*.timer"))
UPDATE_SERVICES = {"tcl-update.service", "tcl-auto-update.service"}
DOCKER_SERVICES = {"tcl-db-backup.service"} | UPDATE_SERVICES
NOTIFY_SERVICE = "tcl-notify-failure@.service"


def unit_settings(name: str, sections=("[Service]", "[Timer]")) -> dict[str, list[str]]:
    """Réglages de la section [Service] (ou [Timer]) : clé → valeurs dans l'ordre."""
    settings: dict[str, list[str]] = {}
    section = None
    for line in (DEPLOYMENT / name).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            section = line
            continue
        if section in sections:
            key, _, value = line.partition("=")
            settings.setdefault(key, []).append(value)
    return settings


def run_sh_services() -> set[str]:
    content = (DEPLOYMENT / "run.sh").read_text(encoding="utf-8")
    return set(re.findall(r"^    ([a-z-]+)\)$", content, flags=re.MULTILINE))


class UnitTests(unittest.TestCase):
    def test_every_service_runs_as_tcl_with_protections(self):
        self.assertIn("tcl-collect.service", SERVICES)
        for name in SERVICES:
            with self.subTest(name):
                settings = unit_settings(name)
                self.assertEqual(settings.get("User"), ["tcl"])
                self.assertEqual(settings.get("Group"), ["tcl"])
                for key, value in {
                    "NoNewPrivileges": "yes",
                    "PrivateTmp": "yes",
                    "ProtectSystem": "strict",
                    "ProtectHome": "@PROTECT_HOME@",
                }.items():
                    self.assertEqual(settings.get(key), [value], key)
                # L'alerte n'a pas besoin des identifiants Grand Lyon.
                self.assertEqual(
                    settings.get("EnvironmentFile"),
                    None if name == NOTIFY_SERVICE else ["/etc/tcl-collect/credentials"],
                )

    def test_every_service_starts_through_the_launcher(self):
        services = run_sh_services()
        for name in SERVICES:
            with self.subTest(name):
                exec_start = unit_settings(name).get("ExecStart")
                self.assertEqual(len(exec_start), 1)
                match = re.fullmatch(r"/bin/bash @PROJECT_DIR@/deployment/run\.sh ([a-z-]+)", exec_start[0])
                self.assertIsNotNone(match, exec_start[0])
                self.assertIn(match.group(1), services)

    def test_only_backup_and_update_have_docker(self):
        for name in SERVICES:
            with self.subTest(name):
                groups = unit_settings(name).get("SupplementaryGroups", [])
                if name == "tcl-auto-update.service":
                    # Courriel de chaque déploiement ; Docker vaut déjà root.
                    self.assertEqual(groups, ["docker msmtp"])
                elif name in DOCKER_SERVICES:
                    self.assertEqual(groups, ["docker"])
                elif name == NOTIFY_SERVICE:
                    # Mot de passe du relais et journaux : l'alerte seule, jamais les collecteurs.
                    self.assertEqual(groups, ["msmtp systemd-journal"])
                else:
                    self.assertEqual(groups, [])

    def test_every_service_but_the_alert_sends_an_alert_on_failure(self):
        for name in SERVICES:
            with self.subTest(name):
                on_failure = unit_settings(name, sections=("[Unit]",)).get("OnFailure")
                # L'alerte ne se déclenche pas elle-même (boucle si le relais est en panne).
                expected = None if name == NOTIFY_SERVICE else ["tcl-notify-failure@%n.service"]
                self.assertEqual(on_failure, expected)

    def test_writable_paths_are_the_data_directories(self):
        for name in SERVICES:
            with self.subTest(name):
                paths = {
                    path for value in unit_settings(name).get("ReadWritePaths", []) for path in value.split()
                }
                expected = set() if name == NOTIFY_SERVICE else {"@DATA_DIR@", "@VEHICLES_DIR@"}
                if name in UPDATE_SERVICES:
                    expected |= {"@PROJECT_DIR@", "@STATE_DIR@"}
                self.assertEqual(paths, expected)

    def test_services_wait_for_the_mounts_of_their_directories(self):
        # Données sur un montage (pool de disques, NAS) : sans cette dépendance, un service
        # lancé au démarrage avant le montage écrit dans le point de montage vide, et le
        # montage masque ensuite ces fichiers.
        for name in SERVICES:
            with self.subTest(name):
                paths = {
                    path for value in unit_settings(name, ("[Unit]",)).get("RequiresMountsFor", [])
                    for path in value.split()
                }
                expected = set() if name == NOTIFY_SERVICE else {"@PROJECT_DIR@", "@DATA_DIR@", "@VEHICLES_DIR@"}
                self.assertEqual(paths, expected)

    def test_only_the_update_creates_group_writable_files(self):
        # Le dépôt est modifiable par le groupe tcl : git pull et npm sous tcl-update doivent
        # créer des fichiers que le compte d'exploitation peut modifier.
        for name in SERVICES:
            with self.subTest(name):
                umask = unit_settings(name).get("UMask")
                self.assertEqual(umask, ["0002"] if name in UPDATE_SERVICES else None)

    def test_docker_home_is_writable_only_by_the_update(self):
        # @STATE_DIR@ est le HOME des services qui ont Docker : un service exposé à Internet
        # qui pourrait y écrire y déposerait un plugin Docker exécuté avec le groupe docker.
        for name in SERVICES:
            with self.subTest(name):
                settings = unit_settings(name)
                self.assertIn('"HOME=@STATE_DIR@"', settings["Environment"][0])
                writable = " ".join(settings.get("ReadWritePaths", []))
                self.assertEqual("@STATE_DIR@" in writable, name in UPDATE_SERVICES)

    def test_aggregation_temporary_files_go_to_a_cache_directory(self):
        for name in ("tcl-aggregate.service", "tcl-pipeline.service"):
            with self.subTest(name):
                self.assertEqual(unit_settings(name).get("CacheDirectory"), [name.removesuffix(".service")])
        content = (DEPLOYMENT / "run.sh").read_text(encoding="utf-8")
        self.assertIn('--output-dir "${CACHE_DIRECTORY:-$PROJECT_DIR/data}"', content)

    def test_only_scheduled_aggregation_records_its_status(self):
        content = (DEPLOYMENT / "run.sh").read_text(encoding="utf-8")
        block = re.search(r"(?ms)^    aggregate\)$(.*?)^        ;;$", content).group(1)
        self.assertIn("--record-task aggregate", block)
        self.assertEqual(content.count("--record-task"), 1)
        self.assertNotIn("--record-task", (DEPLOYMENT.parent / "Makefile").read_text(encoding="utf-8"))

    def test_gtfs_versions_are_pruned_after_the_daily_aggregation(self):
        # Même service que le calcul : jamais pendant le téléchargement d'une version ; un
        # mois de versions complètes gardé (suppression définitive, ROADMAP étape 13).
        content = (DEPLOYMENT / "run.sh").read_text(encoding="utf-8")
        block = re.search(r"(?ms)^    aggregate\)$(.*?)^        ;;$", content).group(1)
        self.assertLess(block.index("aggregate_tcl_passages.py"), block.index("gtfs_prune.py"))
        self.assertIn('gtfs_prune.py --apply --min-age-days 30 --gtfs-dir "$TCL_DATA_DIR/gtfs"', block)

    def test_pattern_shapes_follow_the_daily_aggregation_without_blocking_it(self):
        # V4 : motifs nouveaux des journées récentes ; un échec n'arrête pas le service.
        content = (DEPLOYMENT / "run.sh").read_text(encoding="utf-8")
        block = re.search(r"(?ms)^    aggregate\)$(.*?)^        ;;$", content).group(1)
        self.assertLess(block.index("aggregate_tcl_passages.py"), block.index("pattern_shapes.py"))
        self.assertLess(block.index("pattern_shapes.py"), block.index("gtfs_prune.py"))
        self.assertIn('--shapes-dir "$TCL_DATA_DIR/shapes"', block)
        self.assertIn("|| echo", block[block.index("pattern_shapes.py"):block.index("gtfs_prune.py")])

    def test_daily_aggregation_reads_the_shapes_for_route_gaps(self):
        # Écarts au tracé officiel (doc/calculs.md) : tracés en vigueur à chaque date.
        content = (DEPLOYMENT / "run.sh").read_text(encoding="utf-8")
        block = re.search(r"(?ms)^    aggregate\)$(.*?)^        ;;$", content).group(1)
        command = block[block.index("aggregate_tcl_passages.py"):block.index("pattern_shapes.py")]
        self.assertIn('--shapes-dir "$TCL_DATA_DIR/shapes"', command)

    def test_timers_start_existing_services(self):
        for name in TIMERS:
            with self.subTest(name):
                self.assertIn(unit_settings(name)["Unit"][0], SERVICES)

    def test_install_sh_lists_every_unit(self):
        content = (DEPLOYMENT / "install.sh").read_text(encoding="utf-8")
        listed = re.search(r"^UNITS=\((.*?)\)", content, flags=re.MULTILINE | re.DOTALL).group(1).split()
        self.assertEqual(sorted(listed), sorted(SERVICES + TIMERS))


class PolkitRuleTests(unittest.TestCase):
    def test_rule_allows_only_project_services_and_start_stop_restart(self):
        content = (DEPLOYMENT / "tcl.rules").read_text(encoding="utf-8")
        units = re.search(r"var units = \[(.*?)\];", content, flags=re.DOTALL).group(1)
        verbs = re.search(r"var verbs = \[(.*?)\];", content, flags=re.DOTALL).group(1)
        # L'alerte est démarrée par systemd (OnFailure=), pas par le compte d'exploitation.
        self.assertEqual(
            sorted(re.findall(r'"([^"]+)"', units)),
            [name for name in SERVICES if name != NOTIFY_SERVICE],
        )
        self.assertEqual(sorted(re.findall(r'"([^"]+)"', verbs)), ["restart", "start", "stop"])
        self.assertIn('subject.isInGroup("tcl")', content)
        self.assertIn('"org.freedesktop.systemd1.manage-units"', content)


class ScriptTests(unittest.TestCase):
    def test_shell_scripts_parse(self):
        for path in sorted(DEPLOYMENT.glob("*.sh")):
            with self.subTest(path.name):
                subprocess.run(["bash", "-n", str(path)], check=True)

    def test_root_scripts_do_not_call_sudo_and_update_never_installs_units(self):
        for name in ("install.sh", "uninstall.sh", "run.sh"):
            with self.subTest(name):
                content = (DEPLOYMENT / name).read_text(encoding="utf-8")
                content = re.sub(r"<<EOF\n.*?\nEOF", "", content, flags=re.DOTALL)  # messages
                code = "\n".join(
                    line for line in content.splitlines()
                    if not line.lstrip().startswith("#") and "echo" not in line
                )
                # Un appel à sudo (en début de commande), pas SUDO_USER ni un message.
                self.assertNotRegex(code, r"(?m)(^|[;&|(]|\$\()\s*sudo\s")
        update = (DEPLOYMENT / "update.sh").read_text(encoding="utf-8")
        self.assertNotIn("bash deployment/install.sh", update)

    def run_launcher(self, service: str, environment: dict[str, str], fake_root: bool = False):
        with tempfile.TemporaryDirectory() as directory:
            fake_bin = Path(directory)
            if fake_root:
                fake_id = fake_bin / "id"
                fake_id.write_text("#!/bin/sh\necho 0\n")
                fake_id.chmod(fake_id.stat().st_mode | stat.S_IEXEC)
            env = {"PATH": f"{fake_bin}:{os.environ['PATH']}", **environment}
            return subprocess.run(
                ["bash", str(DEPLOYMENT / "run.sh"), service],
                env=env, capture_output=True, text=True, timeout=30,
            )

    def test_launcher_refuses_root(self):
        result = self.run_launcher("collect", {"TCL_DATA_DIR": "/srv/tcl/data", "TCL_VEHICLES_DIR": "/srv/tcl/data-vehicles"}, fake_root=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("root", result.stderr)

    def test_launcher_requires_the_unit_environment_and_a_known_service(self):
        result = self.run_launcher("collect", {})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("TCL_DATA_DIR", result.stderr)
        result = self.run_launcher("inconnu", {"TCL_DATA_DIR": "/srv/tcl/data", "TCL_VEHICLES_DIR": "/srv/tcl/data-vehicles"})
        self.assertEqual(result.returncode, 2)

    def test_failure_alert_mails_status_and_journal_to_root(self):
        with tempfile.TemporaryDirectory() as directory:
            fake_bin = Path(directory)
            mail = fake_bin / "mail.txt"
            fakes = {
                "systemctl": "echo \"× $4 - Agrégation\"; exit 3",
                "journalctl": "echo \"journal de $2 : ❌ Le pipeline journalier a échoué\"",
                "sendmail": f'[ "$1" = "-t" ] || exit 64; cat > "{mail}"',
            }
            for name, body in fakes.items():
                fake = fake_bin / name
                fake.write_text(f"#!/bin/sh\n{body}\n")
                fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            result = subprocess.run(
                ["bash", str(DEPLOYMENT / "run.sh"), "notify-failure"],
                env={
                    "PATH": f"{fake_bin}:{os.environ['PATH']}",
                    "SENDMAIL": str(fake_bin / "sendmail"),
                    "TCL_DATA_DIR": "/srv/tcl/data",
                    "TCL_VEHICLES_DIR": "/srv/tcl/data-vehicles",
                    "TCL_FAILED_UNIT": "tcl-aggregate.service",
                },
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            content = mail.read_text(encoding="utf-8")
        headers, _, body = content.partition("\n\n")
        self.assertIn("To: root\n", headers)
        subject = re.search(r"^Subject: =\?UTF-8\?B\?(.+)\?=$", headers, flags=re.MULTILINE).group(1)
        self.assertRegex(base64.b64decode(subject).decode(), r"^\[.+\] Échec de tcl-aggregate\.service$")
        self.assertIn("× tcl-aggregate.service - Agrégation", body)
        self.assertIn("journal de tcl-aggregate.service : ❌ Le pipeline journalier a échoué", body)

    def test_update_and_auto_update_share_a_lock(self):
        content = (DEPLOYMENT / "run.sh").read_text(encoding="utf-8")
        self.assertIn('exec 9>"$TCL_STATE_DIR/update.lock"', content)
        self.assertIn('flock -n 9', content)
        source = (PROJECT_ROOT / "scripts" / "auto_update.py").read_text(encoding="utf-8")
        self.assertIn('args.state_file.parent / "update.lock"', source)
        self.assertIn('--state-file "$TCL_STATE_DIR/auto-update.json"', content)

    def test_auto_update_timer_is_installed_and_enabled(self):
        self.assertEqual(unit_settings("tcl-auto-update.timer")["OnCalendar"], ["*:0/15"])
        content = (DEPLOYMENT / "install.sh").read_text(encoding="utf-8")
        self.assertRegex(content, r"systemctl enable [^\n]*(\\\n[^\n]*)*tcl-auto-update\.timer")
        self.assertRegex(content, r"systemctl start [^\n]*tcl-auto-update\.timer")

    def test_update_sh_fast_forwards_main_to_a_tag(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            git = lambda *args, cwd=root / "clone": subprocess.run(
                ["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()
            subprocess.run(["git", "init", "--bare", "-b", "main", str(root / "origin.git")], check=True, capture_output=True)
            subprocess.run(["git", "clone", str(root / "origin.git"), str(root / "work")], check=True, capture_output=True)
            git("config", "user.email", "test@example.invalid", cwd=root / "work")
            git("config", "user.name", "Test", cwd=root / "work")
            (root / "work" / "README").write_text("v1\n")
            (root / "work" / "CHANGELOG.md").write_text("# Journal des changements\n")
            git("add", "README", "CHANGELOG.md", cwd=root / "work"); git("commit", "-m", "v1", cwd=root / "work")
            git("push", "origin", "HEAD:main", cwd=root / "work")
            subprocess.run(["git", "clone", str(root / "origin.git"), str(root / "clone")], check=True, capture_output=True)
            (root / "work" / "README").write_text("v2\n")
            git("commit", "-am", "v2", cwd=root / "work")
            git("tag", "v2026.12.11", cwd=root / "work")
            (root / "work" / "README").write_text("v3 non publié\n")
            git("commit", "-am", "v3", cwd=root / "work")
            git("push", "origin", "HEAD:main", "v2026.12.11", cwd=root / "work")
            (root / "clone" / "deployment").mkdir()
            update = root / "clone" / "deployment" / "update.sh"
            update.write_text((DEPLOYMENT / "update.sh").read_text(encoding="utf-8"))
            (root / "clone" / "deployment" / "site_info.sh").write_text(
                (DEPLOYMENT / "site_info.sh").read_text(encoding="utf-8"))
            result = subprocess.run(
                ["bash", "deployment/update.sh"], cwd=root / "clone", capture_output=True, text=True, timeout=60,
                env={"PATH": os.environ["PATH"], "HOME": directory, "UPDATE_REF": "v2026.12.11",
                     "COMPOSE": "true", "MAKE": "true", "GIT_CONFIG_NOSYSTEM": "1"},
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            # Avancé jusqu'au tag, pas jusqu'au dernier commit de main.
            self.assertEqual((root / "clone" / "README").read_text(), "v2\n")
            self.assertIn("README", result.stdout)
            # Version et journal des changements publiés pour le site (frontend/generated/).
            generated = root / "clone" / "frontend" / "generated"
            info = json.loads((generated / "version.json").read_text())
            self.assertEqual(info["version"], "v2026.12.11")
            self.assertEqual(info["commit"], git("rev-parse", "v2026.12.11^{commit}"))
            self.assertEqual((generated / "CHANGELOG.md").read_text(), "# Journal des changements\n")

    def test_install_creates_missing_data_directories_and_restarts_only_changed_collectors(self):
        content = (DEPLOYMENT / "install.sh").read_text(encoding="utf-8")
        self.assertRegex(content, r'for directory in "\$DATA_DIR" "\$VEHICLES_DIR"; do\n\s+if \[ ! -d "\$directory" \]')
        self.assertNotRegex(content, r"(?m)^systemctl restart tcl-collect")
        self.assertIn('if [[ " ${changed[*]:-} " == *" $unit "* ]]; then', content)

    def test_launcher_keeps_the_collection_intervals(self):
        content = (DEPLOYMENT / "run.sh").read_text(encoding="utf-8")
        self.assertIn("collect_tcl_passages.py --interval 120", content)
        self.assertIn("collect_vehicle_positions.py --interval 30", content)


class PathsTests(unittest.TestCase):
    def paths(self, project: str, units: dict[str, str] | None = None, **environment: str) -> dict[str, str]:
        with tempfile.TemporaryDirectory() as directory:
            for name, content in (units or {}).items():
                (Path(directory) / name).write_text(content)
            script = (
                f'PROJECT_DIR="{project}"; source "{DEPLOYMENT / "paths.sh"}"; '
                'printf "%s\\n" "$DATA_DIR" "$VEHICLES_DIR" "$PROTECT_HOME"'
            )
            env = {"PATH": os.environ["PATH"], "TCL_SYSTEMD_DIR": directory, **environment}
            result = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
        if result.returncode:
            return {"error": result.stderr}
        data, vehicles, protect_home = result.stdout.splitlines()
        return {"data": data, "vehicles": vehicles, "protect_home": protect_home}

    def test_defaults_inside_the_project(self):
        self.assertEqual(
            self.paths("/srv/tcl/app"),
            {"data": "/srv/tcl/app/data/tcl-passages", "vehicles": "/srv/tcl/app/data/tcl-passages-vehicles", "protect_home": "yes"},
        )

    def test_directories_of_old_and_new_installed_units(self):
        old = {
            "tcl-collect.service": "ExecStart=/usr/bin/python3 -u /srv/tcl/app/scripts/collect_tcl_passages.py --interval 120 --output-dir /srv/tcl/data\n",
            "tcl-collect-vehicles.service": "ExecStart=/usr/bin/python3 -u x.py --interval 60 --output-dir /srv/tcl/positions\n",
        }
        self.assertEqual(self.paths("/srv/tcl/app", old)["data"], "/srv/tcl/data")
        self.assertEqual(self.paths("/srv/tcl/app", old)["vehicles"], "/srv/tcl/positions")
        new = {
            "tcl-collect.service": 'Environment="TCL_DATA_DIR=/srv/tcl/data" "TCL_VEHICLES_DIR=/srv/tcl/positions" "TCL_STATE_DIR=/var/lib/tcl"\n',
            "tcl-collect-vehicles.service": 'Environment="TCL_DATA_DIR=/srv/tcl/data" "TCL_VEHICLES_DIR=/srv/tcl/positions"\n',
        }
        self.assertEqual(self.paths("/srv/tcl/app", new)["data"], "/srv/tcl/data")
        self.assertEqual(self.paths("/srv/tcl/app", new)["vehicles"], "/srv/tcl/positions")

    def test_environment_wins_and_home_is_read_only_when_used(self):
        result = self.paths("/home/exploitation/tcl", TCL_DATA_DIR="/srv/tcl/data/")
        self.assertEqual(result["data"], "/srv/tcl/data")
        self.assertEqual(result["vehicles"], "/srv/tcl/data-vehicles")
        self.assertEqual(result["protect_home"], "read-only")

    def test_vehicles_inside_data_are_refused(self):
        result = self.paths("/srv/tcl/app", TCL_DATA_DIR="/srv/tcl/data", TCL_VEHICLES_DIR="/srv/tcl/data/positions")
        self.assertIn("ne doit pas être dans TCL_DATA_DIR", result["error"])


class StatusScheduleTests(unittest.TestCase):
    """Les horaires affichés par le bloc « Statut » suivent le minuteur et run.sh."""

    def test_status_schedule_matches_timers_and_run_sh(self):
        source = (PROJECT_ROOT / "frontend" / "src" / "lib" / "taskStatus.ts").read_text(encoding="utf-8")

        def constant(name: str) -> str:
            match = re.search(rf"export const {name}\s*=\s*([^;]+);", source)
            self.assertIsNotNone(match, name)
            return match.group(1)

        times = re.findall(r"'(\d\d:\d\d)'", constant("AGGREGATE_TIMES"))
        timer = unit_settings("tcl-aggregate.timer")["OnCalendar"]
        self.assertEqual(times, [re.search(r"(\d\d:\d\d):00$", value).group(1) for value in timer])

        run_sh = (DEPLOYMENT / "run.sh").read_text(encoding="utf-8")
        for script, constant_name in (
            ("collect_tcl_passages.py", "COLLECT_INTERVAL_SEC"),
            ("collect_vehicle_positions.py", "VEHICLES_INTERVAL_SEC"),
        ):
            interval = re.search(rf"{script} --interval (\d+)", run_sh)
            self.assertIsNotNone(interval, script)
            self.assertEqual(int(constant(constant_name)), int(interval.group(1)))


if __name__ == "__main__":
    unittest.main()


class ComposeTests(unittest.TestCase):
    """Docker publie ses ports en contournant le pare-feu de l'hôte (ufw) : rien n'est ouvert
    au réseau par défaut, le site public passe par le proxy."""

    def test_ports_are_published_on_localhost_by_default(self):
        content = (PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        ports = re.findall(r'^\s+- "([^"]+)"$', content, flags=re.MULTILINE)
        self.assertEqual(ports, ["127.0.0.1:5432:5432", "${FRONTEND_BIND:-127.0.0.1}:3000:3000"])
