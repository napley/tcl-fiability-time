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
    - niveauseverite: 20 (perturbation), 30, 40 (information) — plus bas = plus grave
    - ligne_cli: code commercial de la ligne (ex: "T4", "212", "NAVI1")
    - ligne_com: code d'exploitation (ex: "3081", "7601"), parfois utilisé par le flux des passages
    - typeobjet / listeobjet: "line" + code de ligne, ou "stop_point" + arrêts séparés par "-"
    - titre: titre court de l'alerte
    - message: description détaillée
    - debut: date de début (YYYY-MM-DD HH:MM:SS)
    - fin: date de fin (YYYY-MM-DD HH:MM:SS)
    - cause: cause courte (ex: "travaux sur les voies")
    - mode: "Bus", "Tramway", "Métro", etc.
    - n: rang de l'alerte dans la réponse, PAS un identifiant stable (voir alert_key)
"""

import base64
import hashlib
import json
import os
from datetime import datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ALERTS_URL = (
    "https://data.grandlyon.com/fr/datapusher/ws/rdata/"
    "tcl_sytral.tclalertetrafic_2/all.json"
)
ALERTS_PAGE_SIZE = 1000
ALERTS_MAX_PAGES = 20


# Champs qui identifient une alerte. `n` n'en fait pas partie : c'est le rang de l'alerte
# dans la réponse, qui change au fil de la journée (relevés du 02/12/2026 : une même
# déviation de la 115 a porté les `n` 167 à 177, et 307 `n` sur 309 ont désigné plusieurs
# alertes). `fin` et `message` non plus : TCL les modifie sur une alerte publiée.
ALERT_KEY_FIELDS = ("ligne_cli", "ligne_com", "typeobjet", "titre", "debut")

# Alertes `typeobjet` = `network` ignorées : le 05/12/2026 de 04:37 à 10:41, l'API a publié
# une alerte « mouvement social » copiée sur 644 lignes, avec le titre et le message d'une
# autre alerte, différents à chaque relevé (« Déviée deux sens - », « Arrêt Choulans
# Tourelles reporté - »…) : ~48 alertes par ligne, du 05/12 au 09/12. Aucun relevé n'en
# contient d'autre ; la grève elle-même était publiée ligne par ligne (`line`).
IGNORED_ALERT_OBJECT_TYPES = frozenset({"network"})


def is_ignored_alert(alert: dict) -> bool:
    """Alerte écartée de l'agrégation (voir IGNORED_ALERT_OBJECT_TYPES)."""
    return str(alert.get("typeobjet") or "").strip() in IGNORED_ALERT_OBJECT_TYPES


def alert_key(alert: dict) -> str:
    """Identifiant stable d'une alerte, calculé sur son contenu ; vide si elle n'en a aucun.

    Préfixé par `a` pour ne jamais ressembler aux anciens identifiants numériques (`n`).
    """
    parts = [str(alert.get(field) or "").strip() for field in ALERT_KEY_FIELDS]
    if not any(parts):
        return ""
    digest = hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()
    return f"a{digest[:16]}"


def clean_alert_message(message: object) -> str:
    """Texte détaillé d'une alerte, espaces normalisés.

    L'API le publie sans balises, mais avec des espaces insécables et des tabulations à
    la place des retours à la ligne. Les renvois à un lien (« en cliquant ici ») restent
    tels quels : le lien n'est pas dans le flux.
    """
    return " ".join(str(message or "").replace("\xa0", " ").split())


def alert_line_ids(alert: dict) -> list[str]:
    """Codes de ligne visés par une alerte : commercial, d'exploitation et objets `line`."""
    line_ids: list[str] = []
    candidates = [alert.get("ligne_cli", ""), alert.get("ligne_com", "")]
    # Pour `stop_point`, listeobjet contient des identifiants d'arrêts, pas des lignes.
    if alert.get("typeobjet", "line") == "line":
        candidates.extend(str(alert.get("listeobjet", "")).split(","))
    for candidate in candidates:
        line_id = str(candidate or "").strip()
        if line_id and line_id not in line_ids:
            line_ids.append(line_id)
    return line_ids


def _fetch_alert_page(credentials: str, start: int) -> dict:
    query = urlencode({"maxfeatures": ALERTS_PAGE_SIZE, "start": start})
    request = Request(f"{ALERTS_URL}?{query}", headers={"Authorization": f"Basic {credentials}"})
    with urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode("utf-8"))


def load_alerts(username: str | None = None, password: str | None = None) -> list[dict] | None:
    """
    Télécharge toutes les alertes trafic TCL depuis l'API OpenData Grand Lyon.

    Retourne une liste de dictionnaires (une par alerte) ou None en cas d'erreur.
    """
    return fetch_alerts(username, password)[0]


def fetch_alerts(
    username: str | None = None, password: str | None = None,
) -> tuple[list[dict] | None, int | None]:
    """Alertes et nombre total annoncé par l'API (`nb_results`, None s'il manque).

    L'API peut renvoyer une partie des alertes seulement : le 04/12/2026, 121 à 123
    alertes pendant 40 min au lieu de ~300 (alertes permanentes depuis 2025 absentes),
    puis 380. Le total annoncé permet de repérer une réponse plus courte que prévu.
    """
    if not username or not password:
        print("  ⚠ Alertes non disponibles (pas d'identifiants Grand Lyon)")
        return None, None

    credentials = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")

    try:
        values: list[dict] = []
        reported_total = None
        for page in range(ALERTS_MAX_PAGES):
            data = _fetch_alert_page(credentials, start=1 + page * ALERTS_PAGE_SIZE)
            if page == 0 and isinstance(data.get("nb_results"), int):
                reported_total = data["nb_results"]
            page_values = data.get("values", [])
            values.extend(page_values)
            if not data.get("next") or len(page_values) < ALERTS_PAGE_SIZE:
                break
        else:
            print(f"  ⚠ Alertes tronquées à {len(values)} (plus de {ALERTS_MAX_PAGES} pages)")

        if not values:
            print("  ⚠ Aucune alerte retournée par l'API")
            return [], reported_total

        print(f"  ✓ Alertes téléchargées : {len(values)} alertes")
        return values, reported_total

    except HTTPError as e:
        if e.code == 401:
            print("  ⚠ Authentification refusée pour les alertes : vérifiez vos identifiants")
        else:
            print(f"  ⚠ Erreur HTTP {e.code} lors du téléchargement des alertes")
        return None, None
    except URLError as e:
        print(f"  ⚠ Erreur réseau lors du téléchargement des alertes : {e.reason}")
        return None, None
    except (OSError, HTTPException, ValueError) as e:
        # Délai de lecture dépassé (TimeoutError), connexion coupée ou réponse non JSON :
        # hors de URLError, ces erreurs arrêtaient l'agrégation (11/12/2026).
        print(f"  ⚠ Erreur lors du téléchargement des alertes : {type(e).__name__}: {e}")
        return None, None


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

    La recherche porte sur les codes commercial et d'exploitation (`alert_line_ids`).
    """
    active = get_active_alerts(alerts, reference_date)
    return [a for a in active if line_id in alert_line_ids(a)]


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
                "most_severe_level": int | None,  # niveauseverite le plus bas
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
        "most_severe_level": None,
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
        severity = alert.get("niveauseverite")
        if isinstance(severity, int) and (
            entry["most_severe_level"] is None or severity < entry["most_severe_level"]
        ):
            entry["most_severe_level"] = severity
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
    - Elle concerne la ligne (code commercial ou d'exploitation, voir `alert_line_ids`)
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
        if line_id not in alert_line_ids(alert):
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
            "alert_id": alert_key(alerte) (identifiant stable, voir alert_key),
            "starts_at": "YYYY-MM-DD HH:MM:SS",
            "ends_at": "YYYY-MM-DD HH:MM:SS",
            "cause": "travaux sur les voies",
            "title": "titre court",
            "affected_lines": ["T4", "T4A"],
            "severity": "SIGNIFICANT_DELAYS",
            "message": "texte détaillé, espaces normalisés",
        },
        ...
    ]

    Les alertes sont dédoublonnées par alert_id (alert_key) et filtrées par date.
    """
    if reference_date is None:
        reference_date = datetime.now()

    seen_ids: set[str] = set()
    service_alerts: list[dict] = []

    for alert in alerts:
        alert_id = alert_key(alert)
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

        # Une date de service est une journée civile (00:00 → 23:59, heure de Paris).
        debut_str = alert.get("debut", "")
        day_start = datetime.strptime(f"{service_date} 00:00:00", "%Y-%m-%d %H:%M:%S")
        day_end = day_start + timedelta(days=1) - timedelta(seconds=1)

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

        affected_lines = alert_line_ids(alert)

        service_alerts.append({
            "alert_id": alert_id,
            "starts_at": debut_str or "",
            "ends_at": fin_str or "",
            "cause": alert.get("cause", ""),
            "title": alert.get("titre", ""),
            "affected_lines": affected_lines,
            "severity": alert.get("typeseverite", ""),
            "message": clean_alert_message(alert.get("message")),
        })

    return service_alerts


def service_alerts_for_dates(alerts: list[dict], service_dates) -> list[dict]:
    """Alertes de `service_alerts` pour plusieurs dates de service (`AAAA-MM-JJ`), sans doublon.

    Même sélection que l'import d'une date : alerte qui chevauche la journée et
    n'est pas terminée à son début.
    """
    unique: dict[str, dict] = {}
    for service_date in service_dates:
        reference_date = datetime.strptime(f"{service_date} 00:00:00", "%Y-%m-%d %H:%M:%S")
        for alert in extract_service_alerts(alerts, service_date, reference_date):
            unique[alert["alert_id"]] = alert
    return list(unique.values())


class AlertBook:
    """Alertes connues pour une période, dédoublonnées par `alert_key`.

    Sources : relevés archivés par la collecte (`.alerts.json`) et flux actuel.
    Les alertes `network` sont écartées (voir IGNORED_ALERT_OBJECT_TYPES).
    Pour une même alerte, la version la plus récemment relevée l'emporte (fin ou
    message modifiés par TCL).
    `alerts` est une liste mise à jour sur place : on peut la transmettre avant
    la lecture des sources, elle se remplit au fil des relevés.
    """

    def __init__(self) -> None:
        self._by_id: dict[str, tuple[datetime, dict]] = {}
        self.alerts: list[dict] = []
        self.snapshot_count = 0

    def add(self, captured_at: datetime, alerts: list[dict], from_snapshot: bool = True) -> None:
        if from_snapshot:
            self.snapshot_count += 1
        for alert in alerts:
            alert_id = alert_key(alert)
            if not alert_id or is_ignored_alert(alert):
                continue
            known = self._by_id.get(alert_id)
            if known is None or captured_at >= known[0]:
                self._by_id[alert_id] = (captured_at, alert)
        self.alerts[:] = [alert for _, alert in self._by_id.values()]
