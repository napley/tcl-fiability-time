#!/usr/bin/env python3
"""
Mesure d'audience en texte, depuis le serveur (`make audience`) : mêmes chiffres que la page
privée `/audience` (doc/site.md, « Mesure d'audience »), lus dans `site_audience`.

Visites par jour, totaux de chaque signal sur 7 jours et sur la période, lignes et journées de
service les plus consultées. Jours en heure de Paris.

Usage :
    python3 scripts/audience_report.py [--days 30]
"""

import argparse
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

KINDS = ("visite", "ligne", "journee", "course", "carte")
CONTENT_KINDS = ("ligne", "journee", "course", "carte")
KIND_LABELS = {
    "visite": "Visites (chargements du site)",
    "ligne": "Lignes affichées",
    "journee": "Journées ouvertes",
    "course": "Courses ouvertes",
    "carte": "Cartes ouvertes",
}
WEEKDAYS = ("lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim.")
TOP_LINES = 15
TOP_DATES = 10
BAR_WIDTH = 40
CONNECT_TIMEOUT = 5

AUDIENCE_QUERY = """
    SELECT day, kind, line_id, consulted_date, count
      FROM site_audience
     WHERE day >= %s
"""


def paris_today(now: datetime | None = None) -> date:
    return (now or datetime.now(ZoneInfo("Europe/Paris"))).astimezone(ZoneInfo("Europe/Paris")).date()


def summarize(rows, today: date, days: int) -> dict:
    """Résumé de lignes `(day, kind, line_id, consulted_date, count)` : même calcul que
    `audienceSummary` (frontend/src/lib/audienceSummary.ts)."""
    period_start = today - timedelta(days=days - 1)
    week_start = today - timedelta(days=6)
    visits = defaultdict(int)
    totals = {kind: {"last7": 0, "period": 0} for kind in KINDS}
    lines = defaultdict(lambda: dict.fromkeys(CONTENT_KINDS, 0))
    dates = defaultdict(int)

    for day, kind, line_id, consulted_date, count in rows:
        if kind not in totals or not period_start <= day <= today:
            continue
        totals[kind]["period"] += count
        if day >= week_start:
            totals[kind]["last7"] += count
        if kind == "visite":
            visits[day] += count
            continue
        if line_id:
            lines[line_id][kind] += count
        if kind != "ligne" and consulted_date is not None:
            dates[consulted_date] += count

    top_lines = sorted(
        ({"line": line, **counts, "total": sum(counts.values())} for line, counts in lines.items()),
        key=lambda item: (-item["total"], item["line"]),
    )[:TOP_LINES]
    top_dates = sorted(dates.items(), key=lambda item: (-item[1], item[0]))[:TOP_DATES]
    return {
        "start": period_start,
        "today": today,
        "visits_by_day": [
            (period_start + timedelta(days=index), visits.get(period_start + timedelta(days=index), 0))
            for index in range(days)
        ],
        "totals": totals,
        "top_lines": top_lines,
        "top_dates": top_dates,
    }


def _number(value: int) -> str:
    """Entier à la française (espace insécable fine entre les milliers)."""
    return f"{value:,}".replace(",", "\u202f")


def _short(day: date) -> str:
    return day.strftime("%d/%m")


def format_report(summary: dict) -> str:
    start, today = summary["start"], summary["today"]
    days = len(summary["visits_by_day"])
    out = [
        f"Audience du {start:%d/%m/%Y} au {today:%d/%m/%Y} ({days} jours, heure de Paris)",
        "Une visite est un chargement du site, pas une personne ; les navigateurs qui refusent "
        "le suivi ne sont pas comptés.",
        "",
        f"{'Signal':<32}{'7 jours':>10}{f'{days} jours':>10}",
    ]
    for kind in KINDS:
        total = summary["totals"][kind]
        out.append(f"{KIND_LABELS[kind]:<32}{_number(total['last7']):>10}{_number(total['period']):>10}")

    out += ["", "Visites par jour"]
    peak = max((count for _, count in summary["visits_by_day"]), default=0)
    for day, count in reversed(summary["visits_by_day"]):
        bar = "█" * round(count / peak * BAR_WIDTH) if peak else ""
        out.append(f"  {WEEKDAYS[day.weekday()]} {_short(day)} {_number(count):>7}  {bar}".rstrip())

    out += ["", f"Lignes les plus consultées ({days} jours)"]
    if summary["top_lines"]:
        out.append(f"  {'Ligne':<10}{'Total':>8}{'Affichée':>10}{'Journées':>10}{'Courses':>9}{'Cartes':>8}")
        for line in summary["top_lines"]:
            out.append(
                f"  {line['line']:<10}{_number(line['total']):>8}{_number(line['ligne']):>10}"
                f"{_number(line['journee']):>10}{_number(line['course']):>9}{_number(line['carte']):>8}"
            )
    else:
        out.append("  Aucune ligne consultée.")

    out += ["", f"Journées de service les plus consultées ({days} jours : journées, courses, cartes)"]
    if summary["top_dates"]:
        out += [f"  {consulted:%d/%m/%Y} {_number(count):>8}" for consulted, count in summary["top_dates"]]
    else:
        out.append("  Aucune journée consultée.")
    return "\n".join(out) + "\n"


def load_rows(config, since: date):
    try:
        import psycopg
    except ImportError as error:
        raise RuntimeError(
            "PostgreSQL driver missing; install dependencies with "
            "`python3 -m pip install -r requirements.txt`"
        ) from error
    try:
        with psycopg.connect(**config, connect_timeout=CONNECT_TIMEOUT) as connection:
            with connection.cursor() as cursor:
                cursor.execute(AUDIENCE_QUERY, (since,))
                return cursor.fetchall()
    except psycopg.errors.UndefinedTable as error:
        raise RuntimeError("Table site_audience absente : lancez `make db-migrate`.") from error
    except (psycopg.Error, OSError) as error:
        raise RuntimeError(f"Lecture de site_audience impossible : {error}") from error


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Mesure d'audience du site, en texte.")
    parser.add_argument("--days", type=int, default=30, help="Nombre de jours, aujourd'hui compris (7 à 366, défaut 30).")
    args = parser.parse_args(argv)
    if not 7 <= args.days <= 366:
        parser.error("--days doit être compris entre 7 et 366.")
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        from scripts.import_to_db import database_config
    except ModuleNotFoundError:
        from import_to_db import database_config
    today = paris_today()
    try:
        rows = load_rows(database_config(), today - timedelta(days=args.days - 1))
    except RuntimeError as error:
        print(f"✗ {error}", file=sys.stderr)
        return 1
    sys.stdout.write(format_report(summarize(rows, today, args.days)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
