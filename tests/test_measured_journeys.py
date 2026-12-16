"""Fiches hybrides (V2) : départ et arrivée mesurés par GPS, estimations `E` à défaut."""

import unittest
from datetime import date, datetime, timedelta, timezone

from scripts.aggregation.hourly import aggregate_by_hour
from scripts.aggregation.journeys import stop_delay_estimate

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


if __name__ == "__main__":
    unittest.main()
