# -*- coding: utf-8 -*-
import io
import os
import sys
import unittest
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import render_lessons as r

MOVS = {"ל_ג בעומר", "מ_ח קניני תורה ועדים תשפ_ו", "כללי", "אלול"}
BGS = {s + ".mp4" for s in ("sky", "clouds", "beach", "sunset")}


def frame(cat, lesson):
    return {"category": cat, "lesson": lesson}


class Background(unittest.TestCase):
    def test_style_by_category(self):
        self.assertEqual(r.resolve_assets("כללי", MOVS, BGS), ("clouds.mp4", "כללי.mov"))
        self.assertEqual(r.resolve_assets("אלול", MOVS, BGS)[0], "beach.mp4")

    def test_unmapped_known_category_uses_default(self):
        self.assertEqual(r.resolve_assets("נפש החיים", MOVS, BGS), (r.DEFAULT_BG, None))

    def test_missing_background_stops(self):
        with self.assertRaises(r.MissingAsset):
            r.resolve_assets("כללי", MOVS, set())


class Gershayim(unittest.TestCase):
    def test_folder_with_underscore_and_with_quote(self):
        for cat in ('ל"ג בעומר', "ל_ג בעומר"):
            self.assertEqual(r.resolve_assets(cat, MOVS, BGS), ("sky.mp4", "ל_ג בעומר.mov"))


class MissingLayer(unittest.TestCase):
    def test_expected_layer_missing_stops(self):
        with self.assertRaises(r.MissingAsset):
            r.resolve_assets("כללי", set(), BGS)

    def test_new_unknown_category_stops(self):
        with self.assertRaises(r.MissingAsset):
            r.resolve_assets("קטגוריה חדשה", MOVS, BGS)


class Plan(unittest.TestCase):
    def test_skips_ketzarim(self):
        self.assertEqual(r.plan([frame("קצר ולענין", "1"), frame("כללי", "2")], set(), {}, 9), [frame("כללי", "2")])

    def test_ketzarim_lesson_skipped_even_with_second_frame(self):
        self.assertEqual(r.plan([frame("כללי", "1"), frame("קצר ולענין", "1")], set(), {}, 9), [])

    def test_done_and_duplicate_frames(self):
        got = r.plan([frame("מועדי השנה", "3"), frame("אלול", "3"), frame("כללי", "4")], {"4"}, {}, 9)
        self.assertEqual(got, [frame("אלול", "3")])

    def test_failed_lesson_not_retried_forever(self):
        rep = {"5": {"status": "failed", "attempts": r.MAX_ATTEMPTS}, "6": {"status": "failed", "attempts": 1}}
        self.assertEqual(r.plan([frame("כללי", "5"), frame("כללי", "6")], set(), rep, 9), [frame("כללי", "6")])

    def test_lesson_waiting_for_a_decision_is_not_rendered(self):
        self.assertEqual(r.plan([frame("כללי", "7")], set(), {"7": {"status": "hold", "reason": "x"}}, 9), [])

    def test_held_folder_counts_as_done(self):
        top = [{"id": "a", "name": r.READY, "mimeType": r.FOLDER},
               {"id": "b", "name": "הוחזק - יש גרסה מונפשת (קצר ולענין)", "mimeType": r.FOLDER},
               {"id": "c", "name": "_תמלולים", "mimeType": r.FOLDER}]
        self.assertEqual(r.finished_folders(top), ["a", "b"])

    def test_limit(self):
        self.assertEqual(len(r.plan([frame("כללי", str(i)) for i in range(9)], set(), {}, 3)), 3)


class Output(unittest.TestCase):
    def test_good(self):
        r.check_output(2417.47, 36262, 1600, 900, True, 2417.456)

    def test_truncated_or_silent_rejected(self):
        for bad in ((2000, 30000, 1600, 900, True), (2417.4, 36000, 1600, 900, True),
                    (2417.4, 36262, 1600, 900, False), (2417.4, 36262, 1280, 720, True)):
            with self.assertRaises(r.BadOutput):
                r.check_output(*bad, 2417.456)


class Retry(unittest.TestCase):
    def err(self, code, body):
        return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(body))

    def test_wait_is_bounded(self):
        waits, calls = [], []

        def opener(*a, **k):
            calls.append(1)
            raise self.err(403, b"rateLimitExceeded")
        with self.assertRaises(r.DriveBusy):
            r.ulopen("u", opener=opener, sleep=waits.append)
        self.assertLessEqual(sum(waits), 120)
        self.assertLessEqual(len(calls), 4)

    def test_other_403_not_retried(self):
        waits = []

        def opener(*a, **k):
            raise self.err(403, b"insufficientPermissions")
        with self.assertRaises(urllib.error.HTTPError):
            r.ulopen("u", opener=opener, sleep=waits.append)
        self.assertEqual(waits, [])


class Trigger(unittest.TestCase):
    """27/12/2026: workflow_run never fired after the 15:58 UTC upload run."""
    WF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".github", "workflows")

    def read(self, name):
        with io.open(os.path.join(self.WF, name), encoding="utf-8") as f:
            return f.read()

    def test_upload_run_starts_render_explicitly(self):
        text = self.read("kolhalashon-upload-refine.yml")
        self.assertIn("  start_render:\n    needs: prepare_frames\n", text)
        job = text.split("  start_render:\n")[1]
        self.assertIn("actions: write", job)
        self.assertIn("gh workflow run kolhalashon-render.yml", job)

    def test_render_has_one_trigger_only(self):
        self.assertNotIn("\n  workflow_run:", self.read("kolhalashon-render.yml"))


if __name__ == "__main__":
    unittest.main()
