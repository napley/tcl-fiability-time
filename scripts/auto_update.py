#!/usr/bin/env python3
"""Déploiement automatique du dernier tag (doc/exploitation.md, « Déploiement automatique par tag »).

Lancé par tcl-auto-update.timer (toutes les 15 min), sous tcl. Prend le tag le plus
récent de la forme vAAAA.MM.JJ[.n] et le déploie avec `UPDATE_REF=<tag>
deployment/update.sh` si :

- il n'est pas déjà déployé (commit du tag atteint par HEAD) ;
- le dépôt est sur main, le tag est sur origin/main et HEAD le précède (avance rapide) ;
- aucune unité, ni la règle polkit, ni install.sh ou paths.sh ne changent (root : refus,
  « sudo make install-units ») ;
- la CI GitHub a réussi pour son commit (API publique, sans jeton) ;
- ni l'agrégation ni un recalcul ne tournent, et il n'est ni entre 05:15 et 06:30, ni entre
  11:45 et 12:15.

Courriel à root (relais du serveur, /etc/aliases) pour un déploiement réussi, un échec,
un refus, ou une attente de plus de 2 h ; une seule fois par tag et par résultat. Un tag
en échec ou refusé n'est pas retenté : un nouveau tag, ou make update, prend le relais.
Le résultat est écrit dans le fichier d'état (lisible par une future page d'état).
"""

import argparse
import fcntl
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Callable
from urllib.error import URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PARIS = ZoneInfo("Europe/Paris")

TAG_PATTERN = re.compile(r"v(\d{4})\.(\d{2})\.(\d{2})(?:\.([1-9]\d*))?")
# Fichiers appliqués seulement par root (sudo make install-units), comme dans update.sh.
MANUAL_PATHS = re.compile(r"deployment/(.*\.(service|timer)|tcl\.rules|install\.sh|paths\.sh)")
# Agrégation de 05:30 puis sauvegarde de 06:00, relance de l'agrégation à 12:00 :
# pas de redémarrage pendant ces créneaux (heure de Paris).
QUIET_WINDOWS = ((time(5, 15), time(6, 30)), (time(11, 45), time(12, 15)))
BUSY_UNITS = ("tcl-aggregate.service", "tcl-pipeline.service")
STUCK_AFTER = timedelta(hours=2)
CI_SUCCESS = {"success", "neutral", "skipped"}


def tag_version(name: str) -> tuple[int, int, int, int] | None:
    """(année, mois, jour, n) d'un tag vAAAA.MM.JJ[.n] à la date valide, sinon None."""
    match = TAG_PATTERN.fullmatch(name)
    if not match:
        return None
    year, month, day, number = match.groups()
    try:
        date(int(year), int(month), int(day))
    except ValueError:
        return None
    return int(year), int(month), int(day), int(number or 1)


def latest_tag(names: list[str]) -> str | None:
    versions = [(tag_version(name), name) for name in names]
    valid = [(version, name) for version, name in versions if version]
    return max(valid)[1] if valid else None


def github_repository(remote_url: str) -> tuple[str, str] | None:
    """(propriétaire, dépôt) d'une adresse GitHub HTTPS ou SSH."""
    match = re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+)/([\w.-]+?)(?:\.git)?/?",
        remote_url.strip(),
    )
    return (match.group(1), match.group(2)) if match else None


def ci_status(check_runs: dict) -> str:
    """« success », « pending » ou « failure » à partir de la réponse check-runs de GitHub.

    Un même contrôle peut avoir tourné deux fois sur le commit (push de main, puis du
    tag) : seule sa dernière exécution compte. Aucun contrôle : CI pas encore lancée.
    """
    latest: dict[str, dict] = {}
    for run in check_runs.get("check_runs", []):
        name = run.get("name", "")
        if name not in latest or run.get("id", 0) > latest[name].get("id", 0):
            latest[name] = run
    if not latest:
        return "pending"
    if any(run.get("status") != "completed" for run in latest.values()):
        return "pending"
    if all(run.get("conclusion") in CI_SUCCESS for run in latest.values()):
        return "success"
    return "failure"


def fetch_check_runs(owner: str, repository: str, sha: str) -> dict:
    request = Request(
        f"https://api.github.com/repos/{owner}/{repository}/commits/{sha}/check-runs?per_page=100",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "tcl-fiability-time-auto-update"},
    )
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def in_quiet_window(now: datetime) -> bool:
    local = now.astimezone(PARIS).time()
    return any(start <= local < end for start, end in QUIET_WINDOWS)


def unit_busy(unit: str) -> bool:
    # Un service oneshot qui tourne est « activating » : is-active ne suffit pas.
    result = subprocess.run(
        ["systemctl", "show", "-p", "ActiveState", "--value", unit],
        capture_output=True, text=True, check=False,
    )
    return result.stdout.strip() in {"active", "activating", "deactivating", "reloading"}


class Git:
    def __init__(self, directory: Path):
        self.directory = directory

    def run(self, *arguments: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", *arguments], cwd=self.directory, capture_output=True, text=True, check=check
        )

    def output(self, *arguments: str) -> str:
        return self.run(*arguments).stdout.strip()

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        return self.run("merge-base", "--is-ancestor", ancestor, descendant, check=False).returncode == 0


@dataclass
class Decision:
    action: str          # nothing, wait, refuse, deploy
    tag: str | None = None
    sha: str | None = None
    reason: str = ""
    changed: tuple[str, ...] = ()


def decide(
    git: Git,
    ci: Callable[[str], str],
    busy: Callable[[], bool],
    now: datetime,
) -> Decision:
    """Ce qu'il faut faire du dernier tag, sans rien modifier (le fetch mis à part)."""
    fetch = git.run("fetch", "--tags", "origin", check=False)
    if fetch.returncode != 0:
        # Réseau ou GitHub indisponible : nouvel essai au cycle suivant, sans alerte en boucle.
        return Decision("nothing", reason="git fetch impossible : " + fetch.stderr.strip()[-200:])
    tag = latest_tag(git.output("tag", "--list", "v*").split())
    if tag is None:
        return Decision("nothing", reason="aucun tag vAAAA.MM.JJ")
    sha = git.output("rev-parse", f"{tag}^{{commit}}")
    head = git.output("rev-parse", "HEAD")
    if git.is_ancestor(sha, head):
        return Decision("nothing", tag, sha, f"{tag} déjà déployé")
    if git.output("rev-parse", "--abbrev-ref", "HEAD") != "main":
        return Decision("refuse", tag, sha, "le dépôt du serveur n'est pas sur la branche main")
    if not git.is_ancestor(sha, "origin/main"):
        return Decision("refuse", tag, sha, f"{tag} n'est pas sur main")
    if not git.is_ancestor(head, sha):
        return Decision("refuse", tag, sha, "historique local divergent : avance rapide impossible")
    changed = tuple(git.output("diff", "--name-only", head, sha).splitlines())
    manual = [path for path in changed if MANUAL_PATHS.fullmatch(path)]
    if manual:
        return Decision(
            "refuse", tag, sha,
            "mise à jour manuelle requise (unités ou installation modifiées : "
            + ", ".join(manual) + ") : relisez le changement, puis make update et sudo make install-units",
            changed,
        )
    status = ci(sha)
    if status == "failure":
        return Decision("refuse", tag, sha, f"la CI a échoué pour {sha[:12]}", changed)
    if status != "success":
        return Decision("wait", tag, sha, "CI en cours ou pas encore lancée", changed)
    if busy():
        return Decision("wait", tag, sha, "agrégation ou recalcul en cours", changed)
    if in_quiet_window(now):
        return Decision("wait", tag, sha, "créneau 05:15-06:30 ou 11:45-12:15 (agrégation et sauvegarde)", changed)
    return Decision("deploy", tag, sha, "", changed)


def read_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def write_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2)
        temporary = Path(handle.name)
    temporary.replace(path)


def send_mail(subject: str, body: str) -> None:
    message = EmailMessage()
    message["To"] = "root"
    message["Subject"] = f"[{socket.gethostname()}] {subject}"
    message.set_content(body)
    sendmail = os.environ.get("SENDMAIL", "/usr/sbin/sendmail")
    subprocess.run([sendmail, "-t"], input=message.as_bytes(), check=True)


def run_update(tag: str) -> tuple[bool, str]:
    environment = {**os.environ, "UPDATE_REF": tag, "FORCE": ""}
    environment.setdefault("COMPOSE", "docker compose")
    environment.setdefault("MAKE", "make")
    result = subprocess.run(
        ["bash", "deployment/update.sh"], cwd=PROJECT_ROOT, env=environment,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False,
    )
    return result.returncode == 0, result.stdout


def describe(decision: Decision) -> str:
    lines = [f"Tag : {decision.tag}", f"Commit : {decision.sha}"]
    if decision.reason:
        lines.append(f"Motif : {decision.reason}")
    if decision.changed:
        lines += ["", "Fichiers modifiés :"] + [f"  {path}" for path in decision.changed]
    return "\n".join(lines)


def process(
    decision: Decision,
    state: dict,
    now: datetime,
    apply: Callable[[str], tuple[bool, str]],
    notify: Callable[[str, str], None],
) -> dict:
    """Applique la décision ; renvoie le nouvel état (courriel une fois par tag et résultat)."""
    if decision.action == "nothing":
        print(decision.reason)
        return state
    same_tag = state.get("tag") == decision.tag
    if same_tag and state.get("result") in {"deployed", "failed", "refused"}:
        print(f"{decision.tag} : déjà traité ({state['result']}), pas de nouvel essai.")
        return state
    at = now.isoformat(timespec="seconds")
    if decision.action == "refuse":
        print(f"Refus de {decision.tag} : {decision.reason}")
        notify(f"Déploiement de {decision.tag} refusé", describe(decision))
        return {"tag": decision.tag, "sha": decision.sha, "result": "refused", "reason": decision.reason, "at": at}
    if decision.action == "wait":
        print(f"{decision.tag} en attente : {decision.reason}")
        waiting_since = state.get("waiting_since") if same_tag and state.get("result") == "waiting" else at
        new_state = {"tag": decision.tag, "sha": decision.sha, "result": "waiting", "reason": decision.reason,
                     "waiting_since": waiting_since, "at": at,
                     "stuck_notified": bool(same_tag and state.get("stuck_notified"))}
        if not new_state["stuck_notified"] and now - datetime.fromisoformat(waiting_since) >= STUCK_AFTER:
            notify(f"Déploiement de {decision.tag} en attente depuis plus de 2 h", describe(decision))
            new_state["stuck_notified"] = True
        return new_state
    print(f"Déploiement de {decision.tag} ({decision.sha[:12]})")
    succeeded, output = apply(decision.tag)
    print(output, end="" if output.endswith("\n") else "\n")
    result = "deployed" if succeeded else "failed"
    tail = "\n".join(output.splitlines()[-60:])
    notify(
        f"{decision.tag} déployé" if succeeded else f"Échec du déploiement de {decision.tag}",
        describe(decision) + "\n\nSortie de update.sh :\n" + tail,
    )
    return {"tag": decision.tag, "sha": decision.sha, "result": result, "at": at}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state-file", type=Path, required=True)
    args = parser.parse_args(argv)

    # Verrou partagé avec make update (deployment/run.sh, service update).
    lock_path = args.state_file.parent / "update.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Une mise à jour est déjà en cours : nouvel essai au prochain cycle.")
            return 0

        git = Git(PROJECT_ROOT)
        repository = github_repository(git.output("remote", "get-url", "origin"))
        if repository is None:
            print("Dépôt d'origine non GitHub : CI invérifiable, rien n'est déployé.", file=sys.stderr)
            return 1

        def ci(sha: str) -> str:
            try:
                return ci_status(fetch_check_runs(*repository, sha))
            except (URLError, OSError, ValueError) as error:
                print(f"API GitHub injoignable ({error}) : nouvel essai au prochain cycle.")
                return "pending"

        now = datetime.now(timezone.utc)
        decision = decide(git, ci, lambda: any(unit_busy(unit) for unit in BUSY_UNITS), now)
        failures = []

        def notify(subject: str, body: str) -> None:
            try:
                send_mail(subject, body)
            except (OSError, subprocess.CalledProcessError) as error:
                failures.append(error)
                print(f"Courriel non envoyé ({error}) : {subject}", file=sys.stderr)

        state = read_state(args.state_file)
        new_state = process(decision, state, now, run_update, notify)
        if new_state is not state:
            write_state(args.state_file, new_state)
        if new_state.get("result") == "failed" and new_state is not state:
            return 1
        return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
