from __future__ import annotations

import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


class FieldUpdateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        database = Path(cls.temp_dir.name) / "test.db"
        shutil.copyfile(ROOT / "instance" / "arfsa.db", database)
        cls.previous_database = os.environ.get("ARFSA_DATABASE")
        os.environ["ARFSA_DATABASE"] = str(database)
        from app import create_app

        cls.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})

    @classmethod
    def tearDownClass(cls):
        if cls.previous_database is None:
            os.environ.pop("ARFSA_DATABASE", None)
        else:
            os.environ["ARFSA_DATABASE"] = cls.previous_database
        cls.temp_dir.cleanup()

    def setUp(self):
        self.client = self.app.test_client()
        self.client.post("/login", data={"username": "admin", "password": "change-me-now"})

    def test_shell_and_worker_share_a_release_and_all_scripts_are_versioned(self):
        version = self.app.config["FIELD_APP_VERSION"]
        page = self.client.get("/field-app/").get_data(as_text=True)
        self.assertIn(f'"appVersion": "{version}"', page)
        for path in ("js/field-app.js", "js/field-updates.js", "js/field-scoring.js", "js/app.js", "css/app.css", "vendor/html2canvas.min.js"):
            self.assertIn(f"/static/{path}?v={version}", page)
        self.assertIn(f"/field-app/scoring-rules.js?v={version}", page)
        worker = self.client.get("/field-app/service-worker.js")
        self.assertEqual(worker.status_code, 200)
        self.assertEqual(worker.headers["Cache-Control"], "no-cache")
        self.assertEqual(worker.headers["Service-Worker-Allowed"], "/field-app/")
        self.assertIn(f'const APP_VERSION = "{version}";', worker.get_data(as_text=True))
        self.assertNotIn("__FIELD_APP_VERSION__", worker.get_data(as_text=True))
        # Even clients sending a previous static-file validator get the full,
        # generated worker, rather than a stale HTTP 304 response.
        response = self.client.get("/field-app/service-worker.js", headers={"If-None-Match": '"old-version"'})
        self.assertEqual(response.status_code, 200)

    def test_worker_precache_files_are_available(self):
        source = self.client.get("/field-app/service-worker.js").get_data(as_text=True)
        paths = re.findall(r'^  "(/[^"?]+)",$', source, re.MULTILINE)
        self.assertGreater(len(paths), 5)
        for path in paths:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                response.close()

    def test_releases_detect_shell_changes_without_manual_version_bumps(self):
        from app import field_app_version

        original = field_app_version(ROOT)
        self.assertEqual(original, field_app_version(ROOT))
        read_bytes = Path.read_bytes
        for changed in ("static/js/field-app.js", "static/css/app.css", "templates/field_app.html", "static/js/field-service-worker.js", "followup_survey.py", "static/js/field-scoring.js"):
            def amended(path):
                content = read_bytes(path)
                return content + b"\nupdated" if path == ROOT / changed else content

            with self.subTest(changed=changed), patch.object(Path, "read_bytes", amended):
                self.assertNotEqual(original, field_app_version(ROOT))
