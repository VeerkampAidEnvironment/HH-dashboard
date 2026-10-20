"""Require the tablet to produce exactly the same outcomes as the server."""
import json
import random
import subprocess
import unittest
from pathlib import Path

from followup_survey import (
    TRAINING_TOPICS, all_questions_for_topics, offline_scoring_rules,
    question_is_active, score_survey,
)
from tests.test_followup_survey import complete_answers, good_section_b_answers


class OfflineScoringTest(unittest.TestCase):
    def test_tablet_matches_server_for_options_boundaries_and_conditional_answers(self):
        baseline = complete_answers(TRAINING_TOPICS)
        baseline.update(good_section_b_answers())
        cases = [{"answers": {}, "topics": TRAINING_TOPICS}]
        for topics in [[], TRAINING_TOPICS, *[[topic] for topic in TRAINING_TOPICS]]:
            cases.append({"answers": baseline, "topics": topics})
        questions = all_questions_for_topics(TRAINING_TOPICS)
        for question in questions:
            values = [option["value"] for option in question.get("options", [])]
            if question["type"] == "multi":
                values = [[], *[[value] for value in values], values[:3]]
            elif question["type"] == "number":
                values = [0, 1, 2, 3, 4, 5, 6, 7, 10, 29, 30, 49, 50, 69, 70]
            for value in values:
                cases.append({"answers": dict(baseline, **{question["id"]: value}), "topics": TRAINING_TOPICS})
        rng = random.Random(140926)
        for _ in range(500):
            answers = dict(baseline)
            for question in questions:
                values = [option["value"] for option in question.get("options", [])]
                if values:
                    answers[question["id"]] = rng.sample(values, rng.randint(0, min(len(values), 3))) if question["type"] == "multi" else rng.choice(values)
                elif question["type"] == "number":
                    answers[question["id"]] = rng.randint(0, 12)
            topics = rng.sample(TRAINING_TOPICS, rng.randint(1, len(TRAINING_TOPICS)))
            cases.append({"answers": answers, "topics": topics})
            # The tablet only submits visible answers. Exercise that path too.
            active_answers = {item["id"]: answers[item["id"]] for item in all_questions_for_topics(topics)
                              if item["id"] in answers and question_is_active(item, answers)}
            cases.append({"answers": active_answers, "topics": topics})
        process = subprocess.run(
            ["node", str(Path(__file__).with_name("score-followup.cjs"))],
            input=json.dumps({"rules": offline_scoring_rules(), "cases": cases}),
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        results = json.loads(process.stdout)
        self.assertEqual(len(results), len(cases))
        for index, (case, actual) in enumerate(zip(cases, results)):
            expected = score_survey(case["answers"], case["topics"])
            self.assertEqual(actual.keys(), expected.keys())
            for key in expected:
                with self.subTest(case=index, key=key, topics=case["topics"]):
                    self.assertEqual(actual[key], expected[key])
