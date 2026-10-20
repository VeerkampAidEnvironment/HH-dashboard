import json
import base64
import os
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path


class OfflineResultSyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        root = Path(__file__).resolve().parents[1]
        database = Path(cls.temp_dir.name) / "test.db"
        shutil.copyfile(root / "instance" / "arfsa.db", database)
        cls.previous_database = os.environ.get("ARFSA_DATABASE")
        os.environ["ARFSA_DATABASE"] = str(database)
        from app import create_app
        cls.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret",
                              "FOLLOWUP_PHOTO_FOLDER": str(Path(cls.temp_dir.name) / "photos")})

    @classmethod
    def tearDownClass(cls):
        if cls.previous_database is None:
            os.environ.pop("ARFSA_DATABASE", None)
        else:
            os.environ["ARFSA_DATABASE"] = cls.previous_database
        cls.temp_dir.cleanup()

    def test_sync_returns_authoritative_outcomes_on_acceptance_and_retry(self):
        from db import get_db
        from followup_survey import PIP, SURVEY_VERSION

        client = self.app.test_client()
        client.post("/login", data={"username": "admin", "password": "change-me-now"})
        with client.session_transaction() as session:
            csrf = session["csrf_token"]
        with self.app.app_context():
            due = get_db().execute(
                """SELECT r.id, r.cbf_name, r.raw_data FROM records r
                   JOIN topic_statuses ts ON ts.record_id=r.id
                   WHERE r.dataset='training' AND r.archived_at IS NULL
                   AND TRIM(r.cbf_name)<>'' AND ts.status_code='FU' AND ts.topic=? LIMIT 1""", (PIP,),
            ).fetchone()
        self.assertIsNotNone(due)
        answers = {"a0_shared_plot": "no", "c1_map_drawn": "no", "h1_radio": "no", "i2_change": "No noticeable change yet",
                   "i3_improve": "More frequent follow-up visits", "consent": "yes"}
        photo = {"name": "best-practice.png", "data": "data:image/png;base64," +
                 base64.b64encode(b"\x89PNG\r\n\x1a\npractice").decode()}
        answers["i4_photos"] = [photo, photo]
        payload = {"cbf": due["cbf_name"], "deviceId": "offline-result-test", "submissions": [{
            "id": "offline-result-test-0001", "type": "followup", "recordId": due["id"],
            "surveyVersion": SURVEY_VERSION,
            "eventDate": date.today().isoformat(), "topics": [PIP], "answers": answers,
            "outcome": {"trainings": {PIP: {"score": 100, "next_action": "none"}}},
        }]}
        response = client.post("/field-app/api/sync", json=payload, headers={"X-CSRF-Token": csrf})
        rejected = response.get_json()["results"][0]
        self.assertEqual(rejected["status"], "rejected")
        self.assertIn("no more than 1 photo", rejected["message"])
        answers["i4_photos"] = [photo]
        summaries = []
        for status in ("accepted", "duplicate"):
            response = client.post("/field-app/api/sync", json=payload, headers={"X-CSRF-Token": csrf})
            self.assertEqual(response.status_code, 200)
            result = response.get_json()["results"][0]
            self.assertEqual(result["status"], status)
            self.assertIsNotNone(result["eventId"])
            summary = result["outcome"]
            self.assertEqual(summary["trainings"][PIP]["score"], 0)
            self.assertEqual(summary["trainings"][PIP]["next_action"], "ct")
            self.assertIn("No household resource map", summary["failure_comments"][0]["comment"])
            summaries.append(summary)
        self.assertEqual(summaries[0], summaries[1])
        with self.app.app_context():
            count = get_db().execute("SELECT COUNT(*) FROM field_events WHERE client_submission_id=?",
                                     ("offline-result-test-0001",)).fetchone()[0]
            self.assertEqual(count, 1)
            stored = get_db().execute(
                "SELECT answers FROM followup_responses WHERE record_id=? ORDER BY id DESC LIMIT 1",
                (due["id"],),
            ).fetchone()
            stored_photos = json.loads(stored["answers"])["i4_photos"]["answer"]
            self.assertEqual(len(stored_photos), 1)
            self.assertTrue((Path(self.app.config["FOLLOWUP_PHOTO_FOLDER"]) / stored_photos[0]["file"]).exists())

    def test_older_saved_visits_keep_their_section_photos_when_synchronized(self):
        from db import get_db
        from followup_survey import PIP

        client = self.app.test_client()
        client.post("/login", data={"username": "admin", "password": "change-me-now"})
        with client.session_transaction() as session:
            csrf = session["csrf_token"]
        with self.app.app_context():
            due = get_db().execute(
                """SELECT r.id, r.cbf_name FROM records r JOIN topic_statuses ts ON ts.record_id=r.id
                   WHERE r.dataset='training' AND r.archived_at IS NULL AND TRIM(r.cbf_name)<>''
                   AND ts.status_code='FU' AND ts.topic=? LIMIT 1""", (PIP,),
            ).fetchone()
        photo = {"name": "saved-photo.png", "data": "data:image/png;base64," +
                 base64.b64encode(b"\x89PNG\r\n\x1a\nolder-photo").decode()}
        answers = {"a0_shared_plot": "no", "c1_map_drawn": "no", "h1_radio": "no",
                   "i2_change": "No noticeable change yet", "i3_improve": "More frequent follow-up visits",
                   "consent": "yes", "c8_photos": [photo, photo], "i4_photos": [photo, photo]}
        payload = {"cbf": due["cbf_name"], "deviceId": "older-photo-test", "submissions": [{
            "id": "older-visit-with-photos", "type": "followup", "recordId": due["id"],
            "eventDate": date.today().isoformat(), "topics": [PIP], "answers": answers,
        }]}
        response = client.post("/field-app/api/sync", json=payload, headers={"X-CSRF-Token": csrf})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        result = response.get_json()["results"][0]
        self.assertEqual(result["status"], "accepted", result)
        with self.app.app_context():
            stored = get_db().execute(
                "SELECT answers FROM followup_responses WHERE record_id=? ORDER BY id DESC LIMIT 1",
                (due["id"],),
            ).fetchone()
            for question_id in ("c8_photos", "i4_photos"):
                photos = json.loads(stored["answers"])[question_id]["answer"]
                self.assertEqual(len(photos), 2)
                self.assertTrue(all((Path(self.app.config["FOLLOWUP_PHOTO_FOLDER"]) / photo["file"]).exists()
                                    for photo in photos))

    def test_scoring_rules_are_delivered_as_javascript(self):
        client = self.app.test_client()
        client.post("/login", data={"username": "admin", "password": "change-me-now"})
        response = client.get("/field-app/scoring-rules.js")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/javascript")
        self.assertIn(b"window.ARFSA_FOLLOWUP_RULES", response.data)
        self.assertIn(b"failure_comments", response.data)
