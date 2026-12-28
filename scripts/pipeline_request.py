#!/usr/bin/env python3
"""Demande de recalcul pour le service tcl-pipeline (make pipeline-background).

`write` (lancé par le compte d'exploitation, membre du groupe tcl) valide les arguments
de `AGGREGATE_ARGS` et les enregistre en JSON dans le dossier d'état ; `run` (lancé par
le service, sous tcl) les relit, les valide de nouveau et exécute
`aggregate_tcl_passages.py --daily-import` avec eux. Aucun shell n'interprète les
arguments, et seules les options d'un recalcul sont acceptées : le fichier, modifiable
par le groupe tcl, ne peut pas faire lancer autre chose.

Plage de dates explicite (`--service-date-from` et `--service-date-to`) et
`PIPELINE_WORKERS` > 1 (`deployment/run.sh`) : une journée par processus, au plus
`PIPELINE_WORKERS` à la fois (`run_parallel`). Chaque processus repart de zéro : la mémoire
ne grossit pas au fil des journées (1,1 Go par journée mesuré le 22/12/2026), et les journées
sont indépendantes (import de chacune dans sa propre transaction, dossiers temporaires
distincts).
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from datetime import date, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
AGGREGATE_SCRIPT = PROJECT_ROOT / "scripts" / "aggregate_tcl_passages.py"

# Options avec valeur, et vérification de la valeur.
VALUE_OPTIONS = {
    "--service-date": "date",
    "--service-date-from": "date",
    "--service-date-to": "date",
    "--line": "line",
}
FLAG_OPTIONS = {"--catch-up", "--verbose"}
# Processus simultanés au plus (garde-fou : chacun prend environ 1,1 Go).
MAX_WORKERS = 8
# Code du calcul journalier : import fait, passages estimés écartés (aggregate_tcl_passages.py).
IMPORTED_WITH_WARNINGS_EXIT = 3
LINE_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,32}")


def validate(arguments: list[str]) -> list[str]:
    """Arguments acceptés tels quels, ou ValueError (option inconnue, valeur invalide)."""
    if not isinstance(arguments, list) or not all(isinstance(item, str) for item in arguments):
        raise ValueError("arguments attendus : liste de chaînes")
    result = []
    index = 0
    while index < len(arguments):
        option = arguments[index]
        name, separator, inline_value = option.partition("=")
        if name in FLAG_OPTIONS and not separator:
            result.append(option)
            index += 1
            continue
        if name not in VALUE_OPTIONS:
            raise ValueError(f"option non permise pour un recalcul : {option!r}")
        if separator:
            value = inline_value
            index += 1
        else:
            if index + 1 >= len(arguments):
                raise ValueError(f"valeur manquante pour {name}")
            value = arguments[index + 1]
            index += 2
        if VALUE_OPTIONS[name] == "date":
            try:
                date.fromisoformat(value)
            except ValueError:
                raise ValueError(f"date invalide pour {name} : {value!r} (AAAA-MM-JJ)") from None
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                raise ValueError(f"date invalide pour {name} : {value!r} (AAAA-MM-JJ)")
        elif not LINE_PATTERN.fullmatch(value):
            raise ValueError(f"ligne invalide : {value!r}")
        result.extend([name, value])
    return result


def write_request(path: Path, arguments: list[str]) -> list[str]:
    """Écrit la demande validée (remplacement atomique, lisible et modifiable par le groupe)."""
    arguments = validate(arguments)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".pipeline-request-", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump({"arguments": arguments}, stream)
        os.chmod(temporary, 0o660)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return arguments


def read_request(path: Path) -> list[str]:
    """Arguments de la demande, validés de nouveau ; ValueError si absente ou invalide."""
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"aucune demande de recalcul ({path}) : lancez make pipeline-background") from None
    except json.JSONDecodeError as error:
        raise ValueError(f"demande illisible ({path}) : {error}") from None
    if not isinstance(content, dict):
        raise ValueError("demande illisible : objet JSON attendu")
    return validate(content.get("arguments", []))


def command(arguments: list[str], environment: dict[str, str] | None = None) -> list[str]:
    """Commande du recalcul ; fichiers temporaires dans CACHE_DIRECTORY (CacheDirectory= de
    tcl-pipeline.service) : le dossier data/ du projet peut manquer et reste en lecture seule."""
    environment = os.environ if environment is None else environment
    output = ["--output-dir", environment["CACHE_DIRECTORY"]] if environment.get("CACHE_DIRECTORY") else []
    return [sys.executable, "-u", str(AGGREGATE_SCRIPT), "--daily-import", *output, *arguments]


def _option(arguments: list[str], name: str) -> str | None:
    """Valeur d'une option d'arguments validés (`validate` les a mis en paires nom, valeur)."""
    for index, item in enumerate(arguments[:-1]):
        if item == name:
            return arguments[index + 1]
    return None


def parallel_dates(arguments: list[str]) -> list[date] | None:
    """Journées à répartir entre processus : plage explicite d'au moins deux jours, sans
    `--service-date` ni `--catch-up` ; None sinon (un seul processus, comme avant)."""
    first, last = _option(arguments, "--service-date-from"), _option(arguments, "--service-date-to")
    if first is None or last is None or "--catch-up" in arguments or _option(arguments, "--service-date"):
        return None
    start, end = date.fromisoformat(first), date.fromisoformat(last)
    if end <= start:
        return None
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


def day_arguments(arguments: list[str], day: date) -> list[str]:
    """Arguments du calcul d'une journée : la plage remplacée par `--service-date`."""
    result, index = [], 0
    while index < len(arguments):
        if arguments[index] in ("--service-date-from", "--service-date-to"):
            index += 2
            continue
        result.append(arguments[index])
        index += 1
    return [*result, "--service-date", day.isoformat()]


def combined_exit(codes: list[int]) -> int:
    """Code le plus grave : 1 si un calcul a échoué, 3 si des passages estimés ont été écartés, 0 sinon."""
    if any(code not in (0, IMPORTED_WITH_WARNINGS_EXIT) for code in codes):
        return 1
    return IMPORTED_WITH_WARNINGS_EXIT if IMPORTED_WITH_WARNINGS_EXIT in codes else 0


def run_parallel(arguments: list[str], days: list[date], workers: int, spawn=subprocess.Popen) -> int:
    """Une journée par processus, au plus `workers` à la fois, dans l'ordre des dates ; chaque
    ligne du journal préfixée par sa journée ; bilan et code le plus grave à la fin."""
    lock = threading.Lock()

    def relay(day: date, stream) -> None:
        for line in stream:
            with lock:
                print(f"[{day.isoformat()}] {line.rstrip()}", flush=True)

    pending, running, codes = list(days), [], {}
    while pending or running:
        while pending and len(running) < workers:
            day = pending.pop(0)
            process = spawn(
                command(day_arguments(arguments, day)), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, cwd=PROJECT_ROOT,
            )
            reader = threading.Thread(target=relay, args=(day, process.stdout), daemon=True)
            reader.start()
            running.append((day, process, reader))
        time.sleep(0.2)
        for item in list(running):
            day, process, reader = item
            if process.poll() is not None:
                reader.join()
                codes[day] = process.returncode
                running.remove(item)
    failed = [day.isoformat() for day, code in sorted(codes.items()) if code not in (0, IMPORTED_WITH_WARNINGS_EXIT)]
    warned = [day.isoformat() for day, code in sorted(codes.items()) if code == IMPORTED_WITH_WARNINGS_EXIT]
    print(f"Recalcul en {workers} processus : {len(days)} journée(s), {len(failed)} en échec"
          + (f" ({', '.join(failed)})" if failed else "")
          + (f", passages estimés écartés le {', '.join(warned)}" if warned else ""), flush=True)
    return combined_exit(list(codes.values()))


def workers_from(environment: dict[str, str]) -> int:
    """`PIPELINE_WORKERS` (deployment/run.sh), borné à 1..MAX_WORKERS ; 1 si absent ou invalide."""
    value = environment.get("PIPELINE_WORKERS", "1")
    return min(int(value), MAX_WORKERS) if value.isdigit() and int(value) >= 1 else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) < 2 or argv[0] not in {"write", "run"}:
        print("Usage : pipeline_request.py write FICHIER [ARGUMENTS…] | run FICHIER", file=sys.stderr)
        return 2
    action, path = argv[0], Path(argv[1])
    try:
        if action == "write":
            arguments = write_request(path, argv[2:])
            print(f"Recalcul demandé : --daily-import {' '.join(arguments)}".rstrip())
            return 0
        arguments = read_request(path)
    except (ValueError, OSError) as error:
        print(f"Erreur : {error}", file=sys.stderr)
        return 1
    print(f"Recalcul : --daily-import {' '.join(arguments)}".rstrip(), flush=True)
    days = parallel_dates(arguments)
    workers = workers_from(os.environ)
    if days is not None and workers > 1:
        return run_parallel(arguments, days, workers)
    os.chdir(PROJECT_ROOT)
    full_command = command(arguments)
    os.execv(full_command[0], full_command)
    return 0  # non atteint


if __name__ == "__main__":
    raise SystemExit(main())
