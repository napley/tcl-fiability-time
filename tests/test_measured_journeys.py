"""Fiches hybrides (V2) : départ et arrivée mesurés par GPS, estimations `E` à défaut."""

import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from scripts.aggregation.hourly import aggregate_by_hour
from scripts.aggregation.journeys import stop_delay_estimate
from scripts.aggregation.positions import VehicleTracks, measure_service_date
from scripts.aggregation.reporting import stop_delay_summary
from tests.test_compare_positions import flat, metres

DAY = "2026-12-04"
# Course prévue (départ, heure) → 30 min de trajet, du premier arrêt « start » au terminus « end ».
TRIPS = {"mesuree": 8, "mixte": 9, "estimee": 10, "gps_seule": 11, "suspecte": 12, "repli": 13}


def gtfs() -> dict:
    return {
        "trip_schedules": {
            trip_id: {
                "trip_id": trip_id, "route_id": "route-t1", "service_id": "vendredi", "direction_id": "0",
                "first_stop_id": "start", "last_stop_id": "end",
                "departure_time_sec": hour * 3600, "arrival_time_sec": hour * 3600 + 1800,
                "scheduled_duration_sec": 1800,
            }
            for trip_id, hour in TRIPS.items()
        },
        "routes": {"route-t1": {"route_short_name": "T1"}},
        "stops": {"end": {"stop_name": "Terminus"}},
        "calendar": [],
        "calendar_dates": [{"service_id": "vendredi", "date": "20261204", "exception_type": "1"}],
    }


def estimate(trip_id: str, stop_id: str, announced: datetime) -> dict:
    """Passage `E` au format réel, observé une minute avant l'heure annoncée (heure de Paris = UTC+1)."""
    observed = announced - timedelta(minutes=1)
    return {
        "ligne": "T1", "direction": "Terminus", "coursetheorique": trip_id, "id": stop_id,
        "heurepassage": announced.strftime("%Y-%m-%d %H:%M:%S"), "delaipassage": "Proche", "type": "E",
        "_snapshot_time": (observed - timedelta(hours=1)).replace(tzinfo=timezone.utc),
        "last_update_fme": observed.strftime("%Y-%m-%d %H:%M:%S"),
    }


def at(hour: int, minute: int) -> datetime:
    return datetime(2026, 12, 4, hour, minute)


# Le flux annonce le départ à l'heure prévue (biais constaté le 08/12/2026) et l'arrivée en retard.
PASSAGES = [
    estimate("mesuree", "start", at(8, 0)), estimate("mesuree", "end", at(8, 33)),
    estimate("mixte", "start", at(9, 0)), estimate("mixte", "end", at(9, 34)),
    estimate("estimee", "start", at(10, 0)), estimate("estimee", "end", at(10, 31)),
    # Annonce sous l'identifiant d'une autre course : 30 min d'avance au départ.
    estimate("suspecte", "start", at(11, 30)), estimate("suspecte", "end", at(12, 32)),
    # Départ estimé, aucune estimation d'arrivée (derniers arrêts en théorique seulement).
    estimate("repli", "start", at(13, 0)),
]
MEASURED = {
    (DAY, "mesuree"): {"start_delay_sec": 150, "end_delay_sec": 120, "rejected": []},
    (DAY, "mixte"): {"start_delay_sec": 120, "end_delay_sec": None, "rejected": []},
    (DAY, "gps_seule"): {"start_delay_sec": 60, "end_delay_sec": 90, "rejected": []},
    (DAY, "suspecte"): {"start_delay_sec": 90, "end_delay_sec": 150, "rejected": []},
}


def journeys(measured=None) -> dict[str, dict]:
    _, _, result = aggregate_by_hour(PASSAGES, gtfs=gtfs(), complete_service_dates=[DAY],
                                     measured_endpoints=measured)
    return {journey["trip_id"]: journey for journey in result}


class MeasuredJourneyTests(unittest.TestCase):
    def test_both_endpoints_measured_replace_the_estimates(self):
        journey = journeys(MEASURED)["mesuree"]
        self.assertEqual((journey["start_delay_sec"], journey["end_delay_sec"]), (150, 120))
        self.assertEqual((journey["start_delay_source"], journey["end_delay_source"]), ("mesure", "mesure"))
        self.assertEqual((journey["start_delay_estimate_sec"], journey["end_delay_estimate_sec"]), (0, 180))
        self.assertEqual((journey["effective_duration_sec"], journey["duration_delta_sec"]), (1770, -30))
        self.assertEqual((journey["start_delay_stop_id"], journey["end_delay_stop_id"]), ("start", "end"))
        self.assertEqual(journey["end_delay_lead_sec"], 0)

    def test_measured_departure_with_estimated_arrival(self):
        journey = journeys(MEASURED)["mixte"]
        self.assertEqual((journey["start_delay_sec"], journey["end_delay_sec"]), (120, 240))
        self.assertEqual((journey["start_delay_source"], journey["end_delay_source"]), ("mesure", "estimation"))
        self.assertEqual(journey["duration_delta_sec"], 120)

    def test_without_measures_the_journeys_are_unchanged(self):
        hybrid, v1 = journeys(MEASURED)["estimee"], journeys()["estimee"]
        self.assertEqual(hybrid, v1)
        self.assertEqual((v1["start_delay_sec"], v1["end_delay_sec"], v1["duration_delta_sec"]), (0, 60, 60))
        self.assertEqual((v1["start_delay_source"], v1["end_delay_source"]), ("estimation", "estimation"))
        self.assertEqual((v1["start_delay_estimate_sec"], v1["end_delay_estimate_sec"]), (0, 60))
        # Sans aucune position : mêmes valeurs qu'en V1, et pas de mesure pour les autres courses.
        self.assertEqual(journeys()["mesuree"]["start_delay_source"], "estimation")

    def test_a_route_cut_short_is_measured_at_the_last_served_stop(self):
        # Demi-tour 8 min avant le terminus : arrivée mesurée au dernier arrêt desservi, durée
        # prévue de la partie desservie (22 min) ; l'estimation au terminus (+4 min) annonçait
        # un passage qui n'a pas eu lieu, gardée à côté seulement.
        measured = {(DAY, "mixte"): {
            "start_delay_sec": 120, "end_delay_sec": 300, "rejected": [], "relayed": False,
            "served_start_stop_id": None, "served_end_stop_id": "avant", "served_start_offset_sec": 0,
            "served_end_lead_sec": 480, "served_duration_sec": 1320,
        }}
        journey = journeys(measured)["mixte"]
        self.assertTrue(journey["route_modified"])
        self.assertEqual((journey["end_delay_sec"], journey["end_delay_source"]), (300, "mesure"))
        self.assertEqual((journey["end_delay_stop_id"], journey["end_delay_lead_sec"]), ("avant", 480))
        self.assertEqual(journey["end_delay_estimate_sec"], 240)
        self.assertEqual((journey["scheduled_duration_sec"], journey["served_start_offset_sec"]), (1320, 0))
        self.assertEqual((journey["effective_duration_sec"], journey["duration_delta_sec"]), (1500, 180))
        # Arrivée non datable au dernier arrêt desservi : ni mesure, ni estimation fictive.
        measured[(DAY, "mixte")]["end_delay_sec"] = None
        journey = journeys(measured)["mixte"]
        self.assertEqual((journey["end_delay_sec"], journey["end_delay_source"], journey["end_delay_lead_sec"]),
                         (None, None, None))
        self.assertEqual(journey["end_delay_stop_id"], "avant")
        self.assertIsNone(journey["duration_delta_sec"])

    def test_a_route_started_on_the_way_is_measured_at_the_first_served_stop(self):
        # Départ 9 min après le premier arrêt prévu : l'estimation du premier arrêt prévu
        # (passage qui n'a pas eu lieu) n'est pas reprise, même sans mesure.
        measured = {(DAY, "estimee"): {
            "start_delay_sec": None, "end_delay_sec": None, "rejected": [], "relayed": False,
            "served_start_stop_id": "milieu", "served_end_stop_id": None, "served_start_offset_sec": 540,
            "served_end_lead_sec": 0, "served_duration_sec": 1260,
        }}
        journey = journeys(measured)["estimee"]
        self.assertTrue(journey["route_modified"])
        self.assertEqual((journey["start_delay_sec"], journey["start_delay_source"]), (None, None))
        self.assertEqual((journey["start_delay_stop_id"], journey["served_start_offset_sec"]), ("milieu", 540))
        self.assertEqual(journey["start_delay_estimate_sec"], 0)
        # Arrivée inchangée : l'estimation au terminus reste valable.
        self.assertEqual((journey["end_delay_sec"], journey["end_delay_source"]), (60, "estimation"))
        self.assertEqual(journey["scheduled_duration_sec"], 1260)
        # Trajet complet : drapeau à faux, décalage nul.
        self.assertEqual((journeys()["estimee"]["route_modified"], journeys()["estimee"]["served_start_offset_sec"]),
                         (False, 0))

    def test_a_trip_seen_only_by_gps_becomes_observed(self):
        self.assertFalse(journeys()["gps_seule"]["is_observed"])
        journey = journeys(MEASURED)["gps_seule"]
        self.assertTrue(journey["is_observed"])
        self.assertEqual((journey["start_delay_sec"], journey["end_delay_sec"], journey["duration_delta_sec"]),
                         (60, 90, 30))
        self.assertEqual((journey["start_delay_estimate_sec"], journey["end_delay_estimate_sec"]), (None, None))

    def test_suspect_rule_applies_to_estimates_only(self):
        self.assertTrue(journeys()["suspecte"]["is_suspect"])
        journey = journeys(MEASURED)["suspecte"]
        self.assertFalse(journey["is_suspect"])
        self.assertEqual(journey["start_delay_estimate_sec"], -30 * 60)  # l'annonce reste consultable
        # Départ mesuré seul : l'arrivée reste une estimation, la règle s'applique toujours.
        only_start = {(DAY, "suspecte"): {"start_delay_sec": 90, "end_delay_sec": None, "rejected": []}}
        self.assertFalse(journeys(only_start)["suspecte"]["is_suspect"])

    def test_hourly_stats_use_the_measured_values(self):
        stats, _, _ = aggregate_by_hour(PASSAGES, gtfs=gtfs(), complete_service_dates=[DAY],
                                        measured_endpoints=MEASURED)
        by_hour = {stat["hour_slot"]: stat for stat in stats}
        self.assertEqual(by_hour[8]["median_delay_sec"], 150)
        self.assertEqual(by_hour[11]["estimated_trip_count"], 1)  # course vue par GPS seulement


# Repli GPS (positions.gps_fallback_arrival) : dernier relevé situé 10 min prévues avant le terminus.
FALLBACK = {"end_delay_sec": 180, "lead_sec": 600, "stop_id": "avant"}


def with_fallback(trip_id: str, **measure) -> dict:
    base = {"start_delay_sec": None, "end_delay_sec": None, "rejected": [], "relayed": False}
    return {(DAY, trip_id): {**base, **measure, "gps_fallback": dict(FALLBACK)}}


class GpsFallbackJourneyTests(unittest.TestCase):
    def test_fallback_is_used_when_the_trip_has_no_other_arrival(self):
        journey = journeys(with_fallback("repli", start_delay_sec=60))["repli"]
        self.assertEqual((journey["end_delay_sec"], journey["end_delay_source"]), (180, "repli_gps"))
        self.assertEqual((journey["end_delay_stop_id"], journey["end_delay_lead_sec"]), ("avant", 600))
        self.assertIsNone(journey["end_delay_estimate_sec"])  # pas d'estimation E
        self.assertEqual((journey["start_delay_sec"], journey["start_delay_source"]), (60, "mesure"))
        self.assertEqual((journey["effective_duration_sec"], journey["duration_delta_sec"]), (1920, 120))
        self.assertFalse(journey["is_suspect"])
        # Sans positions : ni arrivée, ni durée.
        self.assertEqual((journeys()["repli"]["end_delay_sec"], journeys()["repli"]["end_delay_source"]),
                         (None, None))

    def test_fallback_alone_with_the_estimated_departure(self):
        journey = journeys(with_fallback("repli"))["repli"]
        self.assertEqual((journey["start_delay_source"], journey["end_delay_source"]), ("estimation", "repli_gps"))
        self.assertEqual(journey["duration_delta_sec"], 180)

    def test_fallback_is_not_used_when_an_estimate_or_a_measure_exists(self):
        # Estimation E au terminus (+4 min) : elle l'emporte.
        journey = journeys(with_fallback("mixte", start_delay_sec=120))["mixte"]
        self.assertEqual((journey["end_delay_sec"], journey["end_delay_source"]), (240, "estimation"))
        # Arrivée mesurée : la mesure l'emporte.
        journey = journeys(with_fallback("mesuree", start_delay_sec=150, end_delay_sec=120))["mesuree"]
        self.assertEqual((journey["end_delay_sec"], journey["end_delay_source"]), (120, "mesure"))

    def test_fallback_is_not_used_on_a_route_cut_short(self):
        measured = with_fallback(
            "repli", start_delay_sec=60, served_start_stop_id=None, served_end_stop_id="avant",
            served_start_offset_sec=0, served_end_lead_sec=480, served_duration_sec=1320,
        )
        journey = journeys(measured)["repli"]
        self.assertTrue(journey["route_modified"])
        self.assertEqual((journey["end_delay_sec"], journey["end_delay_source"]), (None, None))

    def test_fallback_counts_as_an_estimated_arrival_in_the_statistics(self):
        stats, _, _ = aggregate_by_hour(PASSAGES, gtfs=gtfs(), complete_service_dates=[DAY],
                                        measured_endpoints=with_fallback("repli", start_delay_sec=60))
        by_hour = {stat["hour_slot"]: stat for stat in stats}
        self.assertEqual(by_hour[13]["estimated_trip_count"], 1)
        self.assertEqual(by_hour[13]["median_duration_delta_sec"], 120)


class StopEstimateTests(unittest.TestCase):
    """Retard estimé à un arrêt de la course (V3) : dernière estimation `E` fraîche de l'arrêt."""

    # start (arrivée 9:59, départ 10:00) → milieu (arrivée 10:15, départ 10:16) → end (10:30).
    STOPS = (("start", "milieu", "end"), [35940, 36900, 37800], [36000, 36960, 37800])
    SCHEDULE = {"trip_id": "estimee", "departure_time_sec": 36000, "arrival_time_sec": 37800}

    def estimate_at(self, passage):
        announced = datetime.fromisoformat(passage["heurepassage"])
        return stop_delay_estimate(passage, announced, self.SCHEDULE, self.STOPS, date(2026, 12, 4))

    def test_intermediate_stop_compared_to_its_scheduled_arrival(self):
        passage = estimate("estimee", "milieu", at(10, 17))
        self.assertEqual(self.estimate_at(passage), (1, 120, at(10, 16)))

    def test_first_stop_compared_to_its_scheduled_departure(self):
        self.assertEqual(self.estimate_at(estimate("estimee", "start", at(10, 1)))[:2], (0, 60))

    def test_theoretical_passage_is_ignored(self):
        passage = {**estimate("estimee", "milieu", at(10, 17)), "type": "T"}
        self.assertIsNone(self.estimate_at(passage))

    def test_stale_observation_is_ignored(self):
        # Observée 15 min avant l'heure annoncée (au-delà des 10 min admises).
        passage = estimate("estimee", "milieu", at(10, 17))
        observed = at(10, 2)
        passage["_snapshot_time"] = (observed - timedelta(hours=1)).replace(tzinfo=timezone.utc)
        passage["last_update_fme"] = observed.strftime("%Y-%m-%d %H:%M:%S")
        self.assertIsNone(self.estimate_at(passage))

    def test_stop_unknown_to_the_trip_is_ignored(self):
        self.assertIsNone(self.estimate_at(estimate("estimee", "ailleurs", at(10, 17))))


# Retards à chaque arrêt (V3) : start → milieu (+15 min) → avant (+22 min) → end (+30 min),
# arrêts alignés vers l'est (0, 4,5, 6,6 et 9 km : 5 m/s à l'heure).
STOP_IDS = ("start", "milieu", "avant", "end")
STOP_OFFSETS = (0, 900, 1320, 1800)


def detailed_gtfs() -> dict:
    base = gtfs()
    base["trip_stop_times"] = {
        trip_id: (STOP_IDS, [hour * 3600 + offset for offset in STOP_OFFSETS],
                  [hour * 3600 + offset for offset in STOP_OFFSETS])
        for trip_id, hour in TRIPS.items()
    }
    # Boucle : milieu desservi deux fois (rangs 1 et 3), à 14:15 et 14:25.
    base["trip_schedules"]["boucle"] = {**base["trip_schedules"]["estimee"], "trip_id": "boucle",
                                        "departure_time_sec": 14 * 3600, "arrival_time_sec": 14 * 3600 + 1800}
    base["trip_stop_times"]["boucle"] = (("start", "milieu", "avant", "milieu", "end"),
                                         [50400, 51300, 51600, 51900, 52200], [50400, 51300, 51600, 51900, 52200])
    base["stops"] = {stop_id: {"stop_name": stop_id, "stop_lat": lat, "stop_lon": lon}
                     for stop_id, (lat, lon) in ((stop_id, metres(5 * offset))
                                                 for stop_id, offset in zip(STOP_IDS, STOP_OFFSETS))}
    return base


def seen(trip_id: str, stop_id: str, announced: datetime, observed: datetime) -> dict:
    """Passage `E` au format réel, observé à `observed` (heure de Paris)."""
    return {**estimate(trip_id, stop_id, announced),
            "_snapshot_time": (observed - timedelta(hours=1)).replace(tzinfo=timezone.utc),
            "last_update_fme": observed.strftime("%Y-%m-%d %H:%M:%S")}


STOP_PASSAGES = PASSAGES + [
    # Estimée : milieu annoncé à 10:18 (vu à 10:12), puis à 10:16 (vu à 10:14) : la dernière l'emporte.
    seen("estimee", "milieu", at(10, 18), at(10, 12)), seen("estimee", "milieu", at(10, 16), at(10, 14)),
    # Passage théorique : jamais un retard.
    {**estimate("estimee", "avant", at(10, 40)), "type": "T"},
    estimate("mesuree", "milieu", at(8, 14)), estimate("mixte", "milieu", at(9, 16)),
    estimate("boucle", "start", at(14, 0)), estimate("boucle", "milieu", at(14, 16)),
    estimate("boucle", "milieu", at(14, 27)),
]


def stop_journeys(measured=None) -> dict[str, dict]:
    _, _, result = aggregate_by_hour(STOP_PASSAGES, gtfs=detailed_gtfs(), complete_service_dates=[DAY],
                                     measured_endpoints=measured)
    return {journey["trip_id"]: journey for journey in result}


def measure(trip_id: str, delays: list, **values) -> dict:
    base = {"start_delay_sec": None, "end_delay_sec": None, "rejected": [], "relayed": False}
    return {(DAY, trip_id): {**base, **values, "stop_delays": delays}}


class StopDelaysJourneyTests(unittest.TestCase):
    def test_measured_trip_keeps_the_gps_values_only(self):
        hour = 8 * 3600
        journey = stop_journeys(measure("mesuree", [150, 100, 110, 120], start_delay_sec=150, end_delay_sec=120))["mesuree"]
        self.assertEqual(journey["stop_delays"], {
            "source": "mesure", "stop_ids": list(STOP_IDS),
            "scheduled_sec": [hour + offset for offset in STOP_OFFSETS], "delay_sec": [150, 100, 110, 120],
        })
        # Les extrémités sont celles de la fiche ; l'estimation à milieu (−60 s) n'est pas mêlée.
        self.assertEqual((journey["start_delay_sec"], journey["end_delay_sec"]), (150, 120))

    def test_measured_trip_keeps_its_detours(self):
        # Écart au tracé officiel (doc/calculs.md) : gardé avec les retards mesurés par GPS.
        detours = [{"from": 1, "to": 3, "points": [[4.83, 45.74], [4.835, 45.745], [4.84, 45.74]]}]
        journey = stop_journeys(measure("mesuree", [150, 100, 110, 120], start_delay_sec=150,
                                        end_delay_sec=120, detours=detours))["mesuree"]
        self.assertEqual(journey["stop_delays"]["detours"], detours)
        # Sans écart : pas de champ (fiches inchangées).
        journey = stop_journeys(measure("mesuree", [150, 100, 110, 120], start_delay_sec=150,
                                        end_delay_sec=120, detours=[]))["mesuree"]
        self.assertNotIn("detours", journey["stop_delays"])

    def test_estimated_trip_has_no_detours(self):
        # Retards estimés : la trace GPS ne date aucun arrêt, l'écart n'est pas gardé.
        detours = [{"from": 1, "to": 3, "points": [[4.83, 45.74], [4.84, 45.74]]}]
        journey = stop_journeys(measure("estimee", [None] * 4, detours=detours))["estimee"]
        self.assertEqual(journey["stop_delays"]["source"], "estimation")
        self.assertNotIn("detours", journey["stop_delays"])

    def test_estimated_trip_keeps_the_latest_estimate_of_each_stop(self):
        journey = stop_journeys()["estimee"]
        self.assertEqual(journey["stop_delays"]["source"], "estimation")
        # Départ comparé au départ prévu, milieu à son arrivée prévue (10:15), avant en `T` seulement.
        self.assertEqual(journey["stop_delays"]["delay_sec"], [0, 60, None, 60])
        self.assertEqual(journey["stop_delays"]["scheduled_sec"], [36000, 36900, 37320, 37800])

    def test_gps_trip_without_any_dated_stop_uses_the_estimates(self):
        measured = measure("estimee", [None] * 4, gps_fallback={"end_delay_sec": 180, "lead_sec": 600, "stop_id": "avant"})
        journey = stop_journeys(measured)["estimee"]
        self.assertEqual((journey["stop_delays"]["source"], journey["stop_delays"]["delay_sec"]),
                         ("estimation", [0, 60, None, 60]))

    def test_trip_without_data_has_no_stop_delays(self):
        # Course prévue, absente du flux et sans positions.
        journey = stop_journeys()["gps_seule"]
        self.assertFalse(journey["is_observed"])
        self.assertIsNone(journey["stop_delays"])

    def test_route_cut_short_has_no_delay_after_the_last_served_stop(self):
        cut = {"served_start_stop_id": None, "served_end_stop_id": "avant", "served_start_offset_sec": 0,
               "served_end_lead_sec": 480, "served_duration_sec": 1320}
        # Estimations : celle du terminus, passage qui n'a pas eu lieu, n'est pas reprise.
        journey = stop_journeys(measure("estimee", [None] * 4, **cut))["estimee"]
        self.assertEqual(journey["stop_delays"]["delay_sec"], [0, 60, None, None])
        # Mesures : rien au-delà du dernier arrêt desservi (positions.measure_service_date).
        journey = stop_journeys(measure("mesuree", [150, 100, 130, None], start_delay_sec=150,
                                        end_delay_sec=130, **cut))["mesuree"]
        self.assertEqual(journey["stop_delays"]["delay_sec"], [150, 100, 130, None])

    def test_estimated_arrival_of_a_measured_trip_stays_out_of_the_list(self):
        # Arrivée estimée par `E` au terminus (+4 min) : dans la fiche, pas dans la liste.
        journey = stop_journeys(measure("mixte", [120, 90, None, None], start_delay_sec=120))["mixte"]
        self.assertEqual((journey["end_delay_sec"], journey["end_delay_source"]), (240, "estimation"))
        self.assertEqual(journey["stop_delays"]["delay_sec"], [120, 90, None, None])
        # Repli GPS : idem.
        measured = measure("repli", [60, 70, None, None], start_delay_sec=60,
                           gps_fallback={"end_delay_sec": 180, "lead_sec": 600, "stop_id": "avant"})
        journey = stop_journeys(measured)["repli"]
        self.assertEqual(journey["end_delay_source"], "repli_gps")
        self.assertEqual((journey["stop_delays"]["source"], journey["stop_delays"]["delay_sec"]),
                         ("mesure", [60, 70, None, None]))

    def test_loop_dates_each_visit_of_the_same_stop(self):
        journey = stop_journeys()["boucle"]
        self.assertEqual(journey["stop_delays"]["stop_ids"], ["start", "milieu", "avant", "milieu", "end"])
        self.assertEqual(journey["stop_delays"]["delay_sec"], [0, 60, None, 120, None])

    def test_summary_line(self):
        journeys = stop_journeys(measure("mesuree", [150, 100, 110, 120], start_delay_sec=150, end_delay_sec=120))
        self.assertEqual(
            stop_delay_summary(list(journeys.values())),
            # mesuree (4/4) ; estimées : mixte (2/4), estimee (3/4), suspecte (2/4), repli (1/4), boucle (3/5).
            "  Retards par arrêt : 1 course(s) mesurée(s) par GPS, 5 estimée(s), 64 % des arrêts datés",
        )


class UnchangedJourneysTests(unittest.TestCase):
    """La V3 ajoute des données : les fiches sont identiques avec et sans calcul par arrêt."""

    def tracks(self) -> VehicleTracks:
        def run(hour: int, delay: int, seconds) -> list:
            start = datetime(2026, 12, 4, hour)
            return [(start + timedelta(seconds=t), metres(min(max(5 * (t - delay), 0), 9000))) for t in seconds]

        return VehicleTracks({
            # Suivie de bout en bout : départ et arrivée mesurés, arrêts intermédiaires interpolés.
            "mesuree": flat(run(8, 120, range(-60, 2100, 30))),
            # Vue en route seulement, terminus atteint après 6 min sans relevé : aucune extrémité
            # mesurée, aucun repli, seuls milieu et avant sont datés.
            "gps_seule": flat(run(11, 60, [*range(300, 1800, 30), 2220])),
            # Départ mesuré, perdue avant le terminus : repli GPS (arrivée `E` à défaut).
            "mixte": flat(run(9, 90, range(-60, 1500, 30))),
        })

    def journeys(self, per_stop: bool = True, with_stats: bool = False):
        measured, _ = measure_service_date(self.tracks(), detailed_gtfs(), date(2026, 12, 4))
        if not per_stop:  # mesures telles qu'avant la V3
            measured = {trip_id: {k: v for k, v in value.items() if k != "stop_delays"}
                        for trip_id, value in measured.items()}
        stats, _, result = aggregate_by_hour(
            STOP_PASSAGES, gtfs=detailed_gtfs(), complete_service_dates=[DAY],
            measured_endpoints={(DAY, trip_id): value for trip_id, value in measured.items()})
        return (stats, result) if with_stats else result

    def test_hourly_stats_are_identical_with_and_without_stop_delays(self):
        # Récapitulatif horaire (grille, couleurs, pourcentages) : la V3 n'y change rien.
        with_stats, _ = self.journeys(with_stats=True)
        with mock.patch("scripts.aggregation.positions.measured_stop_delays",
                        lambda track, stops, *_: [None] * len(stops[0])), \
                mock.patch("scripts.aggregation.journeys.stop_delays_record", return_value=None):
            without_stats, without = self.journeys(per_stop=False, with_stats=True)
        self.assertTrue(all(journey["stop_delays"] is None for journey in without))
        self.assertTrue(with_stats)
        self.assertEqual(with_stats, without_stats)

    def test_journeys_are_identical_with_and_without_stop_delays(self):
        with_stops = self.journeys()
        with mock.patch("scripts.aggregation.positions.measured_stop_delays",
                        lambda track, stops, *_: [None] * len(stops[0])), \
                mock.patch("scripts.aggregation.journeys.stop_delays_record", return_value=None):
            without_stops = self.journeys(per_stop=False)
        self.assertTrue(all(journey["stop_delays"] is None for journey in without_stops))
        strip = [{k: v for k, v in journey.items() if k != "stop_delays"} for journey in with_stops]
        self.assertEqual(strip, [{k: v for k, v in journey.items() if k != "stop_delays"} for journey in without_stops])
        # Le test porte bien sur des courses qui ont des retards par arrêt, des deux sources.
        by_trip = {journey["trip_id"]: journey for journey in with_stops}
        # Parti 2 min en retard : départ daté à la sortie du rayon de 250 m (+165 s), passages à
        # 30 m avant milieu et avant (+114 s), arrivée à l'entrée du rayon de 150 m (+105 s).
        self.assertEqual(by_trip["mesuree"]["stop_delays"]["delay_sec"], [165, 114, 114, 105])
        self.assertEqual((by_trip["mesuree"]["start_delay_sec"], by_trip["mesuree"]["end_delay_sec"]), (165, 105))
        self.assertEqual(by_trip["gps_seule"]["stop_delays"]["delay_sec"], [None, 54, 54, None])
        self.assertFalse(by_trip["gps_seule"]["is_observed"])
        self.assertEqual(by_trip["mixte"]["stop_delays"]["source"], "mesure")
        self.assertEqual(by_trip["estimee"]["stop_delays"]["source"], "estimation")


if __name__ == "__main__":
    unittest.main()
