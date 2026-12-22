import io
import unittest
from contextlib import redirect_stderr
from datetime import date, datetime, timezone

from scripts.audience_report import format_report, paris_today, parse_args, summarize

TODAY = date(2026, 12, 22)


def row(day, kind, line="", consulted=None, count=1):
    return (date.fromisoformat(day), kind, line, date.fromisoformat(consulted) if consulted else None, count)


class SummarizeTest(unittest.TestCase):
    def test_visits_by_day_cover_the_period_with_zeros(self):
        summary = summarize([
            row("2026-12-22", "visite", count=3),
            row("2026-12-22", "visite", "C25", count=2),
            row("2026-12-20", "visite", count=4),
            row("2026-11-22", "visite", count=99),  # hors période
        ], TODAY, 30)
        self.assertEqual(len(summary["visits_by_day"]), 30)
        self.assertEqual(summary["visits_by_day"][0], (date(2026, 11, 23), 0))
        self.assertEqual(summary["visits_by_day"][-1], (TODAY, 5))
        self.assertEqual(summary["visits_by_day"][-3], (date(2026, 12, 20), 4))
        self.assertEqual(summary["totals"]["visite"], {"last7": 9, "period": 9})

    def test_totals_over_seven_days_and_period(self):
        summary = summarize([
            row("2026-12-22", "course", "31", "2026-12-20", 2),
            row("2026-12-16", "course", "31", "2026-12-15", 5),
            row("2026-12-15", "course", "31", "2026-12-15", 7),
        ], TODAY, 30)
        self.assertEqual(summary["totals"]["course"], {"last7": 7, "period": 14})

    def test_top_lines_and_dates_count_content_only_with_stable_order(self):
        summary = summarize([
            row("2026-12-22", "visite", "C25", count=50),
            row("2026-12-22", "ligne", "C25", count=3),
            row("2026-12-21", "carte", "C25", "2026-12-19", 1),
            row("2026-12-22", "ligne", "115", count=2),
            row("2026-12-22", "journee", "115", "2026-12-19", 2),
            row("2026-12-22", "ligne", "31", count=4),
        ], TODAY, 30)
        self.assertEqual([(line["line"], line["total"]) for line in summary["top_lines"]],
                         [("115", 4), ("31", 4), ("C25", 4)])
        self.assertEqual(summary["top_lines"][0],
                         {"line": "115", "ligne": 2, "journee": 2, "course": 0, "carte": 0, "total": 4})
        self.assertEqual(summary["top_dates"], [(date(2026, 12, 19), 3)])


class FormatReportTest(unittest.TestCase):
    def test_report_lists_totals_days_lines_and_dates(self):
        report = format_report(summarize([
            row("2026-12-22", "visite", count=1200),
            row("2026-12-21", "visite", count=600),
            row("2026-12-22", "course", "C25", "2026-12-19", 3),
        ], TODAY, 7))
        self.assertIn("Audience du 16/12/2026 au 22/12/2026 (7 jours, heure de Paris)", report)
        self.assertIn("Visites (chargements du site)", report)
        self.assertIn("1\u202f800", report)
        self.assertIn("  mar. 22/12   1\u202f200  " + "█" * 40, report)
        self.assertIn("  lun. 21/12     600  " + "█" * 20, report)
        self.assertIn("  mer. 16/12       0\n", report)
        self.assertIn("  C25", report)
        self.assertIn("  19/12/2026        3", report)

    def test_empty_report(self):
        report = format_report(summarize([], TODAY, 30))
        self.assertIn("Aucune ligne consultée.", report)
        self.assertIn("Aucune journée consultée.", report)


class OptionsTest(unittest.TestCase):
    def test_days_bounds(self):
        self.assertEqual(parse_args([]).days, 30)
        self.assertEqual(parse_args(["--days", "7"]).days, 7)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            parse_args(["--days", "6"])

    def test_paris_day_after_midnight(self):
        self.assertEqual(paris_today(datetime(2026, 12, 21, 23, 30, tzinfo=timezone.utc)), TODAY)


if __name__ == "__main__":
    unittest.main()
