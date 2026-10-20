import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import canonical_fields, create_app, insert_application_record, rebuild_statuses
from db import get_db, revert_audit_action, utc_now
from identity_review import revision_for, source_token
from training import TRAINING_TOPICS


def seed_records(connection, profiles, name="CHEBET SHARON TEST", dataset="training"):
    ids = []
    for index, profile in enumerate(profiles):
        raw = {"Name" if dataset == "training" else "Project Participant": name, "Sex": "F", "Age group": "Adult", **profile}
        farmer_id = connection.execute("INSERT INTO farmers(created_at) VALUES(?)", (utc_now(),)).lastrowid
        connection.execute("UPDATE farmers SET uid=? WHERE id=?", (f"ARF-{farmer_id:06d}", farmer_id))
        cbf = raw.pop("__cbf", "CBF One")
        record_id = insert_application_record(connection, farmer_id, dataset, raw,
                                              canonical_fields(connection, dataset, raw, cbf))
        connection.execute("UPDATE records SET source_row=? WHERE id=?", (index + 100, record_id))
        rebuild_statuses(connection, record_id, dataset, raw)
        ids.append(record_id)
    connection.commit()
    return ids


class IdentityReviewTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.environment = patch.dict(os.environ, {"ARFSA_DATABASE": str(Path(self.temp.name) / "review.db")})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.app = create_app({"TESTING": True, "SECRET_KEY": "identity-test"})
        self.client = self.app.test_client()
        self.client.post("/login", data={"username": "admin", "password": "change-me-now"})
        with self.client.session_transaction() as session:
            self.csrf = session["csrf_token"]

    def seed(self, profiles, **kwargs):
        with self.app.app_context():
            return seed_records(get_db(), profiles, **kwargs)

    def snapshot(self, ids):
        return get_db().execute(
            f"SELECT r.*, f.uid FROM records r JOIN farmers f ON f.id=r.farmer_id WHERE r.id IN ({','.join('?' for _ in ids)}) ORDER BY r.id", ids,
        ).fetchall()

    def payload(self, ids, partitions):
        with self.app.app_context():
            revision = revision_for(get_db(), self.snapshot(ids))
        return {"record_ids": ids, "revision": revision,
                "groups": [{"record_ids": group, "survivor_id": group[0], "choices": {}} for group in partitions]}

    def post(self, path, payload):
        return self.client.post(path, json=payload, headers={"X-CSRF-Token": self.csrf})

    def resolve(self, payload):
        response = self.post("/duplicates/preview", payload)
        self.assertEqual(response.status_code, 200, response.data)
        for group, plan in zip(payload["groups"], response.json["groups"]):
            group["choices"] = {conflict["key"]: conflict["options"][0]["token"] for conflict in plan["conflicts"]}
        return payload

    def test_ten_records_split_into_two_pairs_and_six_individuals_and_revert(self):
        topic = TRAINING_TOPICS[0]
        ids = self.seed([
            {"Village": "Village A", f"Training 1 - {topic}": "2026-01-10"},
            {"Village": "Village A", f"Training 1 - {topic}": "2026-02-10"},
            {"Village": "Village B"}, {"Village": "Village B"},
            *[{"Village": f"Village {index}"} for index in range(6)],
        ])
        partitions = [ids[:2], ids[2:4], *[[record_id] for record_id in ids[4:]]]
        payload = self.payload(ids, partitions)
        with self.app.app_context():
            original = [dict(row) for row in self.snapshot(ids)]
        response = self.post("/duplicates/split", payload)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.json["people"], response.json["archived"]), (8, 2))
        with self.app.app_context():
            connection = get_db()
            rows = self.snapshot(ids)
            self.assertEqual(sum(not row["archived_at"] for row in rows), 8)
            self.assertEqual(len({row["farmer_id"] for row in rows}), 8)
            self.assertEqual([dict(row) for row in rows[4:]], original[4:])
            raw = json.loads(rows[0]["raw_data"])
            self.assertEqual(raw[f"Training 1 - {topic}"], "2026-01-10")
            self.assertEqual(raw[f"Training 2 - {topic}"], "2026-02-10")
            self.assertEqual(connection.execute("SELECT count(*) FROM duplicate_reviews WHERE status='rejected'").fetchone()[0], 43)
            self.assertEqual(connection.execute("SELECT count(*) FROM duplicate_reviews WHERE status='merged'").fetchone()[0], 2)
        self.assertNotIn(b'data-duplicate-name="CHEBET SHARON TEST"', self.client.get("/matches?view=duplicates").data)
        saved = self.client.get("/matches?view=duplicates&status=rejected")
        self.assertIn(b"CHEBET SHARON TEST", saved.data)
        with self.app.app_context():
            connection = get_db()
            revert_audit_action(connection, response.json["audit_id"], "admin")
            connection.commit()
            self.assertEqual([dict(row) for row in self.snapshot(ids)], original)
            self.assertEqual(connection.execute("SELECT count(*) FROM duplicate_reviews").fetchone()[0], 0)

    def test_conflicts_only_include_current_members_and_any_matching_source_is_valid(self):
        ids = self.seed([{"Parish": "One"}, {"Parish": "One"}, {"Parish": "Two"}, {"Parish": "Three"}])
        payload = self.payload(ids, [ids[:2]])
        preview = self.post("/duplicates/preview", payload)
        self.assertEqual(preview.json["groups"][0]["conflicts"], [])
        payload["groups"][0]["record_ids"].append(ids[2])
        preview = self.post("/duplicates/preview", payload)
        conflict = preview.json["groups"][0]["conflicts"][0]
        self.assertEqual(conflict["key"], "Parish")
        self.assertEqual([option["record_id"] for option in conflict["options"]], ids[:3])
        payload["groups"].append({"record_ids": ids[3:], "survivor_id": ids[3], "choices": {}})
        payload["groups"][0]["choices"]["Parish"] = source_token(ids[1], "Parish")
        self.assertEqual(self.post("/duplicates/split", payload).status_code, 200)

    def test_missing_zero_and_unicode_field_values(self):
        ids = self.seed([{"Téléphone": "", "Number of Birds Vaccinated": 0}, {"Téléphone": "123", "Number of Birds Vaccinated": 5}])
        payload = self.payload(ids, [ids])
        preview = self.post("/duplicates/preview", payload)
        conflicts = preview.json["groups"][0]["conflicts"]
        self.assertEqual([conflict["key"] for conflict in conflicts], ["Number of Birds Vaccinated"])
        payload["groups"][0]["choices"]["Number of Birds Vaccinated"] = source_token(ids[0], "Number of Birds Vaccinated")
        self.assertEqual(self.post("/duplicates/split", payload).status_code, 200)
        with self.app.app_context():
            raw = json.loads(self.snapshot(ids)[0]["raw_data"])
            self.assertEqual(raw["Number of Birds Vaccinated"], 0)
            self.assertEqual(raw["Téléphone"], "123")

    def test_conflicting_same_training_event_scores_require_resolution(self):
        topic = TRAINING_TOPICS[0]
        ids = self.seed([{f"Training 1 - {topic}": "2026-01-01", f"Follow up score 1 - {topic}": score} for score in (20, 80)])
        payload = self.payload(ids, [ids])
        conflict = self.post("/duplicates/preview", payload).json["groups"][0]["conflicts"][0]
        self.assertTrue(conflict["history"])
        self.assertEqual(self.post("/duplicates/split", payload).status_code, 400)
        payload["groups"][0]["choices"][conflict["key"]] = conflict["options"][1]["token"]
        self.assertEqual(self.post("/duplicates/split", payload).status_code, 200)
        with self.app.app_context():
            self.assertEqual(json.loads(self.snapshot(ids)[0]["raw_data"])[f"Follow up score 1 - {topic}"], 80)

    def test_unresolved_or_excluded_source_cannot_be_saved(self):
        ids = self.seed([{"Village": "One"}, {"Village": "Two"}, {"Village": "Three"}])
        payload = self.payload(ids, [ids[:2], ids[2:]])
        for token in (None, source_token(ids[2], "Village"), "invalid"):
            payload["groups"][0]["choices"]["Village"] = token
            response = self.post("/duplicates/split", payload)
            self.assertEqual(response.status_code, 400)
        with self.app.app_context():
            self.assertTrue(all(not row["archived_at"] for row in self.snapshot(ids)))

    def test_overflow_in_second_group_leaves_first_group_untouched(self):
        topic = TRAINING_TOPICS[0]
        ids = self.seed([{}, {}, *[{f"Training 1 - {topic}": f"2026-0{index}-01"} for index in range(1, 5)]])
        payload = self.payload(ids, [ids[:2], ids[2:]])
        preview = self.post("/duplicates/preview", payload)
        self.assertTrue(preview.json["groups"][1]["errors"])
        self.assertEqual(self.post("/duplicates/split", payload).status_code, 400)
        with self.app.app_context():
            self.assertTrue(all(not row["archived_at"] for row in self.snapshot(ids)))
            self.assertEqual(get_db().execute("SELECT count(*) FROM duplicate_reviews").fetchone()[0], 0)

    def test_stale_archived_new_and_previously_reviewed_records_rejected(self):
        ids = self.seed([{}, {}])
        for update in ("UPDATE records SET updated_at='later' WHERE id=?", "UPDATE records SET archived_at='later' WHERE id=?"):
            payload = self.payload(ids, [ids])
            with self.app.app_context():
                get_db().execute(update, (ids[0],)); get_db().commit()
            self.assertEqual(self.post("/duplicates/split", payload).status_code, 400)
        with self.app.app_context():
            get_db().execute("UPDATE records SET archived_at=NULL"); get_db().commit()
        payload = self.payload(ids, [[record_id] for record_id in ids])
        self.assertEqual(self.post("/duplicates/split", payload).status_code, 200)
        self.assertEqual(self.post("/duplicates/split", payload).status_code, 400)
        payload = self.payload(ids, [ids])
        with self.app.app_context():
            get_db().execute("UPDATE records SET name='CHEBET SHARON TEST' WHERE id=?", (ids[0],))
            get_db().execute("UPDATE records SET source_row=NULL WHERE id=?", (ids[0],)); get_db().commit()
        self.seed([{}])
        self.assertEqual(self.post("/duplicates/split", payload).status_code, 400)

    def test_invalid_partitions_and_csrf(self):
        ids = self.seed([{}, {}, {}])
        base = self.payload(ids, [ids])
        variants = [None, [], {}, {**base, "groups": []}, {**base, "groups": [None]}]
        for group_ids in ([ids[0]], [ids[0], ids[0]], ids + [999999], [str(ids[0]), *ids[1:]]):
            variants.append({**base, "groups": [{"record_ids": group_ids, "survivor_id": ids[0]}]})
        variants.append({**base, "groups": [{"record_ids": ids, "survivor_id": 999999}]})
        variants.append({**base, "groups": base["groups"] * 2})
        for payload in variants:
            with self.subTest(payload=payload):
                self.assertEqual(self.post("/duplicates/split", payload).status_code, 400)
        self.assertEqual(self.client.post("/duplicates/split", json=base).status_code, 400)

    def test_separate_existing_confirmed_identity_is_blocked(self):
        ids = self.seed([{}, {}])
        with self.app.app_context():
            connection = get_db()
            rows = self.snapshot(ids)
            connection.execute("UPDATE records SET farmer_id=? WHERE id=?", (rows[0]["farmer_id"], ids[1]))
            connection.commit()
        payload = self.payload(ids, [[record_id] for record_id in ids])
        self.assertIn("already share", self.post("/duplicates/split", payload).json["error"])

    def test_cbf_choice_and_fh_attendance_are_preserved(self):
        ids = self.seed([{"__cbf": "CBF A", "Care groups - Session 1": 1}, {"__cbf": "CBF B", "Care groups - Session 2": 1}], dataset="care")
        payload = self.resolve(self.payload(ids, [ids]))
        payload["groups"][0]["choices"]["__cbf_name__"] = source_token(ids[1], "__cbf_name__")
        self.assertEqual(self.post("/duplicates/split", payload).status_code, 200)
        with self.app.app_context():
            row = self.snapshot(ids)[0]
            self.assertEqual(row["cbf_name"], "CBF B")
            raw = json.loads(row["raw_data"])
            self.assertEqual((raw["Care groups - Session 1"], raw["Care groups - Session 2"]), (1, 1))

    def test_page_contains_comparison_controls_and_escaped_data(self):
        self.seed([{"Village": "</script><script>alert(1)</script>"}, {}])
        page = self.client.get("/matches?view=duplicates")
        self.assertEqual(page.status_code, 200, page.data)
        self.assertIn(b"Save identity split", page.data)
        self.assertIn(b"own person group", page.data)
        self.assertIn(b"Drag a record onto a person group", page.data)
        self.assertNotIn(b"</script><script>alert(1)</script>", page.data)

    def test_failure_during_merge_rolls_back_every_group(self):
        ids = self.seed([{}, {}, {}, {}])
        payload = self.payload(ids, [ids[:2], ids[2:]])
        with self.app.app_context():
            original = [dict(row) for row in self.snapshot(ids)]
        with patch("app.reassign_duplicate_event_history", side_effect=[None, RuntimeError("failure")]):
            with self.assertRaises(RuntimeError):
                self.post("/duplicates/split", payload)
        with self.app.app_context():
            self.assertEqual([dict(row) for row in self.snapshot(ids)], original)


if __name__ == "__main__":
    unittest.main()
