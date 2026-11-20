#!/usr/bin/env python3
"""Collecte périodique des prochains passages TCL et Rhônexpress."""

import argparse
import base64
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


API_URL = (
    "https://data.grandlyon.com/fr/datapusher/ws/rdata/"
    "tcl_sytral.tclpassagearret/all.json"
    "?maxfeatures=100000&start=1"
    "&filename=prochains-passages-reseau-transports-commun-"
    "lyonnais-rhonexpress-disponibilites-temps-reel"
)


def collect(output_dir: Path, interval: float, username: str, password: str) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    credentials = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    request = Request(API_URL, headers={"Authorization": f"Basic {credentials}"})
    print(f"Collecte toutes les {interval:g} secondes dans {output_dir} (Ctrl+C pour arrêter).")

    while True:
        started_at = time.monotonic()
        try:
            with urlopen(request, timeout=20) as response:
                body = response.read()
            json.loads(body)
        except HTTPError as error:
            if error.code == 401:
                raise SystemExit(
                    "Authentification refusée (HTTP 401) : vérifiez vos identifiants Grand Lyon."
                ) from error
            print(f"Échec de la récupération : {error}", file=sys.stderr)
        except (URLError, TimeoutError, json.JSONDecodeError) as error:
            print(f"Échec de la récupération : {error}", file=sys.stderr)
        else:
            timestamp = datetime.now(timezone.utc)
            filename = timestamp.strftime("%Y%m%dT%H%M%S.%fZ.json")
            destination = output_dir / filename
            destination.write_bytes(body)
            print(f"{timestamp.isoformat()} — {len(body)} octets enregistrés dans {destination}")

        time.sleep(max(0, interval - (time.monotonic() - started_at)))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Enregistre périodiquement les prochains passages TCL et Rhônexpress."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/tcl-passages"),
        help="répertoire des instantanés JSON (défaut : data/tcl-passages)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=30,
        help="intervalle entre deux collectes, en secondes (défaut : 30)",
    )
    args = parser.parse_args()
    if args.interval <= 0:
        parser.error("--interval doit être supérieur à zéro")

    username = os.environ.get("GRANDLYON_API_USERNAME")
    password = os.environ.get("GRANDLYON_API_PASSWORD")
    if not username or not password:
        parser.error(
            "définissez GRANDLYON_API_USERNAME et GRANDLYON_API_PASSWORD "
            "avec les identifiants fournis par data.grandlyon.com"
        )

    try:
        collect(args.output_dir, args.interval, username, password)
    except KeyboardInterrupt:
        print("\nCollecte arrêtée.")


if __name__ == "__main__":
    main()
