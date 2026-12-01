#!/usr/bin/env python3
"""
Chargement des alertes trafic TCL depuis l'API OpenData Grand Lyon.

Ce module télécharge les alertes actives (perturbations, informations) depuis
data.grandlyon.com et les filtre pour extraire les lignes concernées.

Usage :
    from scripts.alerts_loader import load_alerts, get_active_alerts_for_line

    # Charger les alertes
    alerts = load_alerts(username=..., password=...)

    # Filtrer les alertes actives pour une ligne donnée
    t4_alerts = get_active_alerts_for_line(alerts, "T4")

Champs retournés par alerte :
    - type: "Perturbation", "Information", "Information ligne"
    - typeseverite: "SIGNIFICANT_DELAYS", "OTHER_EFFECT"
    - niveauseverite: 0-100 (plus élevé = plus grave)
    - ligne_cli: ID de la ligne (ex: "T4", "C", "60")
    - titre: titre court de l'alerte
    - message: description détaillée
    - debut: date de début (YYYY-MM-DD HH:MM:SS)
    - fin: date de fin (YYYY-MM-DD HH:MM:SS)
    - cause: cause courte (ex: "travaux sur les voies")
    - mode: "Bus", "Tramway", "Métro", etc.
"""

import base64
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ALERTS_URL = (
    "https://data.grandlyon.com/fr/datapusher/ws/rdata/"
    "tcl_sytral.tclalertetrafic_2/all.json"
)


def load_alerts(username: str | None = None, password: str | None = None) -> list[dict] | None:
    """
    Télécharge toutes les alertes trafic TCL depuis l'API OpenData Grand Lyon.

    Retourne une liste de dictionnaires (une par alerte) ou None en cas d'erreur.
    """
    if not username or not password:
        print("  ⚠ Alertes non disponibles (pas d'identifiants Grand Lyon)")
        return None

    credentials = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    request = Request(ALERTS_URL, headers={"Authorization": f"Basic {credentials}"})

    try:
        with urlopen(request, timeout=15) as response:
            data = json.loads(response.read().decode("utf-8"))

        values = data.get("values", [])
        if not values:
            print("  ⚠ Aucune alerte retournée par l'API")
            return []

        print(f"  ✓ Alertes téléchargées : {len(values)} alertes")
        return values

    except HTTPError as e:
        if e.code == 401:
            print("  ⚠ Authentification refusée pour les alertes : vérifiez vos identifiants")
        else:
            print(f"  ⚠ Erreur HTTP {e.code} lors du téléchargement des alertes")
        return None
    except URLError as e:
        print(f"  ⚠ Erreur réseau lors du téléchargement des alertes : {e.reason}")
        return None


def get_active_alerts(alerts: list[dict], reference_date: datetime | None = None) -> list[dict]:
    """
    Filtre les alertes actives à une date donnée (par défaut, la date actuelle).

    Une alerte est active si sa date de fin est >= la date de référence.
    Si la date de fin est manquante, l'alerte est considérée comme active.
    """
    if reference_date is None:
        reference_date = datetime.now()

    active = []
    for alert in alerts:
        fin_str = alert.get("fin", "")
        if fin_str:
            try:
                fin = datetime.strptime(fin_str, "%Y-%m-%d %H:%M:%S")
                if fin >= reference_date:
                    active.append(alert)
            except ValueError:
                # Si le format ne peut être parsé, on considère l'alerte comme active
                active.append(alert)
        else:
            # Pas de date de fin = alerte active
            active.append(alert)

    return active


def get_active_alerts_for_line(
    alerts: list[dict], line_id: str, reference_date: datetime | None = None
) -> list[dict]:
    """
    Retourne les alertes actives concernent une ligne donnée.

    La recherche se fait sur le champ `ligne_cli` (ID de la ligne).
    """
    active = get_active_alerts(alerts, reference_date)
    return [a for a in active if a.get("ligne_cli", "") == line_id]


def get_perturbations_for_line(
    alerts: list[dict], line_id: str, reference_date: datetime | None = None
) -> list[dict]:
    """
    Retourne uniquement les perturbations (pas les informations) actives pour une ligne.

    Utile pour annoter les créneaux horaires affectés par des retards.
    """
    active = get_active_alerts_for_line(alerts, line_id, reference_date)
    return [a for a in active if a.get("type") == "Perturbation"]


def summarize_alerts(alerts: list[dict], reference_date: datetime | None = None) -> dict:
    """
    Retourne un résumé des alertes actives, regroupées par ligne.

    Retourne un dict :
    {
        "active_count": int,
        "by_line": {
            "T4": {
                "count": int,
                "perturbations": int,
                "max_severity": int,
                "titles": ["...", ...]
            },
            ...
        }
    }
    """
    from collections import defaultdict

    active = get_active_alerts(alerts, reference_date)

    by_line: dict[str, dict] = defaultdict(lambda: {
        "count": 0,
        "perturbations": 0,
        "max_severity": 0,
        "titles": [],
    })

    for alert in active:
        line = alert.get("ligne_cli", "")
        if not line:
            continue

        entry = by_line[line]
        entry["count"] += 1
        if alert.get("type") == "Perturbation":
            entry["perturbations"] += 1
        severity = alert.get("niveauseverite", 0)
        if severity > entry["max_severity"]:
            entry["max_severity"] = severity
        entry["titles"].append(alert.get("titre", ""))

    return {
        "active_count": len(active),
        "by_line": dict(by_line),
    }


def load_alerts_from_env() -> list[dict] | None:
    """
    Charge les alertes en lisant les identifiants depuis les variables d'environnement
    (ou le fichier .env s'il existe).

    Retourne la liste des alertes ou None si les identifiants ne sont pas disponibles.
    """
    # Charger .env s'il existe
    env_path = Path(".env")
    if env_path.exists():
        for line in env_path.read_text().strip().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                os.environ[key.strip()] = value.strip()

    username = os.getenv("GRANDLYON_API_USERNAME", "")
    password = os.getenv("GRANDLYON_API_PASSWORD", "")

    if not username or not password:
        return None

    return load_alerts(username, password)


def check_alert_overlap(
    alerts: list[dict],
    service_date: str,
    line_id: str,
    hour_slot: int,
    reference_date: datetime | None = None,
) -> list[dict]:
    """
    Retourne les alertes actives qui chevauchent un créneau horaire donné.

    Une alerte chevauche un créneau si :
    - Elle concerne la ligne (ligne_cli == line_id)
    - Elle est active à la date de référence (ou à la service_date)
    - Sa période [debut, fin] chevauche le créneau [service_date hour_slot, service_date hour_slot+1]

    Si debut/fin sont manquants, l'alerte est considérée comme active toute la journée.

    Retourne la liste des alertes qui chevauchent ce créneau.
    """
    if reference_date is None:
        reference_date = datetime.now()

    overlapping = []

    for alert in alerts:
        # Vérifier la ligne
        alert_line = alert.get("ligne_cli", "")
        if alert_line != line_id:
            continue

        # Vérifier si l'alerte est active
        fin_str = alert.get("fin", "")
        if fin_str:
            try:
                fin = datetime.strptime(fin_str, "%Y-%m-%d %H:%M:%S")
                if fin < reference_date:
                    continue
            except ValueError:
                pass

        # Vérifier le chevauchement avec le créneau horaire
        try:
            slot_start = datetime.strptime(
                f"{service_date} {hour_slot:02d}:00:00", "%Y-%m-%d %H:%M:%S"
            )
            slot_end = datetime.strptime(
                f"{service_date} {hour_slot + 1:02d}:00:00", "%Y-%m-%d %H:%M:%S"
            )
        except ValueError:
            overlapping.append(alert)
            continue

        # Déterminer la période de l'alerte
        debut_str = alert.get("debut", "")
        alert_start = None
        alert_end = None

        if debut_str:
            try:
                alert_start = datetime.strptime(debut_str, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                pass

        if fin_str:
            try:
                alert_end = datetime.strptime(fin_str, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                pass

        # Vérifier le chevauchement
        if alert_start is not None and alert_end is not None:
            if alert_start < slot_end and alert_end > slot_start:
                overlapping.append(alert)
        elif alert_start is not None:
            if alert_start < slot_end:
                overlapping.append(alert)
        elif alert_end is not None:
            if alert_end > slot_start:
                overlapping.append(alert)
        else:
            overlapping.append(alert)

    return overlapping


def extract_service_alerts(
    alerts: list[dict],
    service_date: str,
    reference_date: datetime | None = None,
) -> list[dict]:
    """
    Extrait les alertes actives pour une date donnée, au format léger pour la table service_alerts.

    Retourne une liste de dictionnaires légers :
    [
        {
            "alert_id": "n" (identifiant de l'alerte),
            "starts_at": "YYYY-MM-DD HH:MM:SS",
            "ends_at": "YYYY-MM-DD HH:MM:SS",
            "cause": "travaux sur les voies",
            "title": "titre court",
            "affected_lines": ["T4", "T4A"],
            "severity": "SIGNIFICANT_DELAYS",
        },
        ...
    ]

    Les alertes sont dédoublonnées par alert_id et filtrées par date.
    """
    if reference_date is None:
        reference_date = datetime.now()

    seen_ids: set[str] = set()
    service_alerts: list[dict] = []

    for alert in alerts:
        alert_id = str(alert.get("n", ""))
        if not alert_id or alert_id in seen_ids:
            continue

        # Vérifier si l'alerte est active
        fin_str = alert.get("fin", "")
        if fin_str:
            try:
                fin = datetime.strptime(fin_str, "%Y-%m-%d %H:%M:%S")
                if fin < reference_date:
                    continue
            except ValueError:
                pass

        # A service date runs from 03:01 to 03:00 the following day.
        debut_str = alert.get("debut", "")
        day_start = datetime.strptime(
            f"{service_date} 03:01:00", "%Y-%m-%d %H:%M:%S"
        )
        day_end = day_start + timedelta(days=1) - timedelta(minutes=1)

        overlaps_day = True
        if debut_str and fin_str:
            try:
                a_start = datetime.strptime(debut_str, "%Y-%m-%d %H:%M:%S")
                a_end = datetime.strptime(fin_str, "%Y-%m-%d %H:%M:%S")
                overlaps_day = a_start <= day_end and a_end >= day_start
            except ValueError:
                pass
        elif debut_str:
            try:
                a_start = datetime.strptime(debut_str, "%Y-%m-%d %H:%M:%S")
                overlaps_day = a_start <= day_end
            except ValueError:
                pass
        elif fin_str:
            try:
                a_end = datetime.strptime(fin_str, "%Y-%m-%d %H:%M:%S")
                overlaps_day = a_end >= day_start
            except ValueError:
                pass

        if not overlaps_day:
            continue

        seen_ids.add(alert_id)

        # Extraire les lignes affectées
        ligne_cli = alert.get("ligne_cli", "")
        liste_objet = alert.get("listeobjet", "")

        affected_lines: list[str] = []
        if ligne_cli:
            affected_lines.append(ligne_cli)
        if liste_objet and liste_objet != ligne_cli:
            for l in liste_objet.split(","):
                l = l.strip()
                if l and l not in affected_lines:
                    affected_lines.append(l)

        service_alerts.append({
            "alert_id": alert_id,
            "starts_at": debut_str or "",
            "ends_at": fin_str or "",
            "cause": alert.get("cause", ""),
            "title": alert.get("titre", ""),
            "affected_lines": affected_lines,
            "severity": alert.get("typeseverite", ""),
        })

    return service_alerts


def archive_alerts(
    alerts: list[dict],
    archive_dir: Path,
    timestamp: str | None = None,
) -> Path:
    """
    Archive les alertes dans un fichier JSON pour conservation historique.

    Similaire aux instantanés de passages, cela permet de recouper les alertes
    avec les données de passages pour une analyse postérieure.

    Retourne le chemin du fichier d'archive créé.
    """
    archive_dir.mkdir(parents=True, exist_ok=True)

    if timestamp is None:
        timestamp = datetime.now().strftime("%Y%m%dT%H%M%S.%fZ")

    filename = f"{timestamp}.json"
    output_path = archive_dir / filename

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(alerts, f, indent=2, ensure_ascii=False)

    return output_path
