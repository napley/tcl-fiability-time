#!/usr/bin/env python3
"""Demande de recalcul pour le service tcl-pipeline (make pipeline-background).

`write` (lancé par le compte d'exploitation, membre du groupe tcl) valide les arguments
de `AGGREGATE_ARGS` et les enregistre en JSON dans le dossier d'état ; `run` (lancé par
le service, sous tcl) les relit, les valide de nouveau et exécute
`aggregate_tcl_passages.py --daily-import` avec eux. Aucun shell n'interprète les
arguments, et seules les options d'un recalcul sont acceptées : le fichier, modifiable
par le groupe tcl, ne peut pas faire lancer autre chose.
"""

import json
import os
import re
import sys
import tempfile
from datetime import date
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
    os.chdir(PROJECT_ROOT)
    full_command = command(arguments)
    os.execv(full_command[0], full_command)
    return 0  # non atteint


if __name__ == "__main__":
    raise SystemExit(main())
