import unittest
from datetime import date

from followup_survey import (
    BIO_INPUTS,
    FINANCIAL,
    KITCHEN,
    PIP,
    POULTRY,
    PACKAGE_STOP_RULES,
    SURVEY_SECTIONS,
    SUSTAINABLE,
    SWC,
    age_from_birth_year,
    age_group_from_birth_year,
    all_questions_for_topics,
    build_survey,
    collect_failure_comments,
    _recommended_action,
    _score_b_item,
    question_is_active,
    package_stop_triggers,
    score_survey,
    score_package_question,
    validate_answers,
)


def good_section_b_answers():
    return {
        "b1_food_groups": ["maize", "beans", "cabbage"],
        "b2_cover": "mulch", "b2_1_mulch": "over_50",
        "b3_features": ["roots"], "b3_2_roots": "isolated",
        "b4_structures": ["grass"], "b4_1_width": "full", "b4_2_contour": "yes",
        "b5_preparation": "holes", "b5_1_old_marks": "none", "b5_2_extent": "whole",
        "b6_weeds": "spot", "b7_arrangement": "mixed", "b8_trees": ["boundary"],
        "b9_traces": "identified", "b9_previous_crop": "beans", "b9_differs": "yes", "b9_1_farmer": "yes",
        "b10_pest_method": "biological", "b10_1_damage": 1, "b10_2_severe": 0,
        "b10_3_chemical_change": "reduced", "b11_inputs": ["manure"],
        "b11_1_location": "whole", "b11_2_method": "surface", "b12_macrofauna": 5,
    }


def complete_answers(topics):
    answers = {}
    for item in all_questions_for_topics(topics):
        if item["type"] == "training_list":
            continue
        if item["id"] == "b5_preparation":
            answers[item["id"]] = "minimum"
            continue
        if item["id"] == "a0_shared_plot":
            answers[item["id"]] = "no"
            continue
        if item["type"] == "ranking":
            answers[item["id"]] = [option["value"] for option in item.get("options", [])]
            continue
        if item["type"] == "photos":
            answers[item["id"]] = []
            continue
        if item["type"] == "multi":
            choices = item.get('options', [])
            answers[item["id"]] = [choices[0]['value']] if choices else []
        elif item.get("options"):
            answers[item["id"]] = item["options"][0]["value"]
        elif item["type"] == "number":
            answers[item["id"]] = item.get("min_value", 0)
        elif item["type"] == "date":
            answers[item["id"]] = "1990-01-01"
        else:
            answers[item["id"]] = "Recorded"
    return answers


class FollowupSurveyScoringTest(unittest.TestCase):
    def test_question_metrics_use_package_item_and_critical_rules(self):
        self.assertEqual(score_package_question("b2_cover", "erosion_water", {"b2_cover": "mulch"}).points, 2)
        self.assertEqual(score_package_question("b2_1_mulch", "erosion_water", {
            "b2_cover": "mulch", "b2_1_mulch": "over_50",
        }).points, 1)
        self.assertTrue(score_package_question("b5_preparation", "erosion_water", {
            "b5_preparation": "fully_tilled",
        }).critical)
        erosion = score_package_question("b3_features", "erosion_water", {
            "b3_features": ["rills", "roots"], "b3_1_rills": "deep", "b3_2_roots": "widespread",
        })
        self.assertIsNone(erosion.points)
        self.assertTrue(erosion.critical)
        self.assertIsNone(score_package_question("b9_previous_crop", "crop_diversification", {
            "b9_previous_crop": "maize",
        }).points)
        answers = {"b9_traces": "identified", "b9_differs": "no"}
        self.assertEqual(score_package_question("b9_traces", "crop_diversification", answers).points, 1)
        self.assertEqual(score_package_question("b9_traces", "soil_cover_fertility", answers).points, 2)

    def test_critical_rule_audit_matches_the_questionnaire(self):
        critical_questions = {
            rule.get("question") for rule in PACKAGE_STOP_RULES if rule["critical"] and rule.get("question")
        }
        self.assertEqual(critical_questions, {
            "b1_food_groups", "b5_preparation", "b4_structures", "b10_pest_method",
            "b10_1_damage", "b10_2_severe", "c1_map_drawn", "e1_income_change",
            "d5_structures", "e3_within_means", "e4_invested",
            "f1_location", "f2_1_unhealthy", "f3_isolation",
        })
        severe_rule = next(rule for rule in PACKAGE_STOP_RULES if rule["operator"] == "count_matches_gte")
        self.assertEqual(severe_rule["packages"], ["erosion_water"])
        self.assertEqual(severe_rule["threshold"], 2)

    def test_critical_answers_stop_only_the_failed_package_questions(self):
        b_questions = {item["id"]: item for item in all_questions_for_topics([SUSTAINABLE])}
        crop_failed = {"b1_food_groups": ["coffee"]}
        self.assertIn("crop_diversification", package_stop_triggers(crop_failed))
        self.assertTrue(question_is_active(b_questions["b7_arrangement"], crop_failed))  # Pest still needs B7.

        tillage_failed = {"b5_preparation": "fully_tilled"}
        self.assertFalse(question_is_active(b_questions["b11_inputs"], tillage_failed))
        self.assertTrue(question_is_active(b_questions["b7_arrangement"], tillage_failed))

        erosion_failed = {
            "b5_preparation": "minimum", "b3_features": ["rills", "roots"],
            "b3_1_rills": "deep", "b3_2_roots": "widespread",
        }
        self.assertFalse(question_is_active(b_questions["b4_structures"], erosion_failed))
        self.assertTrue(question_is_active(b_questions["b8_trees"], erosion_failed))

        pest_failed = {"b10_pest_method": "biological", "b10_1_damage": 6}
        self.assertFalse(question_is_active(b_questions["b10_2_severe"], pest_failed))
        self.assertFalse(question_is_active(b_questions["b10_3_chemical_change"], pest_failed))

    def test_b1_uses_crop_choices_and_requires_three_crops_across_two_groups(self):
        questions = {item["id"]: item for item in all_questions_for_topics([SUSTAINABLE])}
        b1 = questions["b1_food_groups"]
        self.assertEqual(
            b1["label"],
            "Walking the plot, which of the following crops do you see planted? (tick all that apply)",
        )
        self.assertEqual(len(b1["options"]), 36)
        self.assertEqual(b1["options"][-1], {"value": "other", "label": "Other (specify)"})
        self.assertEqual(questions["b1_other_crop"]["guide_parent"], "b1_food_groups")
        cases = (
            (["maize", "sorghum", "millet"], False),
            (["maize", "beans", "coffee", "barley"], False),
            (["maize", "beans", "cabbage"], True),
            (["maize", "beans", "other"], True),
        )
        for crops, passed in cases:
            with self.subTest(crops=crops):
                result = _score_b_item("b1_food_groups", "crop_diversification", {"b1_food_groups": crops})
                self.assertEqual(result.points, 2 if passed else 0)
                self.assertEqual(result.critical, not passed)
                self.assertEqual("crop_diversification" not in package_stop_triggers({"b1_food_groups": crops}), passed)
        answers = complete_answers([SUSTAINABLE])
        answers.update({"b1_food_groups": ["maize", "beans", "other"], "b1_other_crop": ""})
        self.assertEqual(validate_answers(answers, [SUSTAINABLE]), "Answer B1.a: Specify the other crop.")

    def test_b9_previous_crop_uses_the_standardized_crop_list(self):
        questions = {item["id"]: item for item in all_questions_for_topics([SUSTAINABLE])}
        self.assertEqual(
            questions["b9_traces"]["label"],
            "On a random plot, Can a previous crop be identified from residue, stubble or physical traces?",
        )
        previous_crop = questions["b9_previous_crop"]
        b1_values = [option["value"] for option in questions["b1_food_groups"]["options"]]
        self.assertEqual(previous_crop["type"], "choice")
        self.assertEqual([option["value"] for option in previous_crop["options"]], b1_values[:-1])

    def test_b11_inputs_and_manure_share_match_the_revised_questionnaire(self):
        questions = {item["id"]: item for item in all_questions_for_topics([SUSTAINABLE])}
        self.assertEqual(
            [option["label"] for option in questions["b11_inputs"]["options"]],
            [
                "Manure or compost visible", "Bio-fertilizer preparation materials present",
                "Traces of synthetic fertilizer (bags, containers ...)", "None",
            ],
        )
        self.assertEqual(
            [option["value"] for option in questions["b11_1_location"]["options"]],
            ["whole", "most", "half", "section"],
        )
        for value, expected in (("whole", 2), ("most", 2), ("half", 1), ("section", 0)):
            with self.subTest(value=value):
                result = _score_b_item(
                    "b11_1_location", "soil_cover_fertility",
                    {"b11_inputs": ["manure"], "b11_1_location": value},
                )
                self.assertEqual(result.points, expected)

    def test_single_training_critical_answers_end_the_remaining_package_questions(self):
        cases = (
            (PIP, {"c1_map_drawn": "no"}, "c2_current_map"),
            (KITCHEN, {"d5_structures": ["none"]}, "d6_seed_storage"),
            (FINANCIAL, {"e1_budget": "complete", "e1_12_months": "yes", "e1_income_change": "decrease"}, "e2_decisions"),
            (FINANCIAL, {"e3_within_means": "no"}, "e4_invested"),
            (FINANCIAL, {"e3_within_means": "yes", "e4_invested": "no"}, "e5_savings"),
            (POULTRY, {"f1_location": "free"}, "f1_1_structure"),
            (POULTRY, {"f1_location": "house", "f2_visible": 5, "f2_1_unhealthy": 4}, "f3_isolation"),
            (POULTRY, {"f1_location": "house", "f2_visible": 5, "f2_1_unhealthy": 1, "f3_isolation": "mixed"}, "f4_records"),
        )
        for topic, answers, next_question in cases:
            with self.subTest(topic=topic, next_question=next_question):
                questions = {item["id"]: item for item in all_questions_for_topics([topic])}
                self.assertFalse(question_is_active(questions[next_question], answers))
                self.assertEqual(score_survey(answers, [topic])["trainings"][topic]["score"], 0)

    def test_fully_tilled_skips_three_package_question_sets_and_fails_them(self):
        section_b = next(section for section in SURVEY_SECTIONS if section["id"] == "B")
        questions = {item["id"]: item for item in section_b["questions"]}
        self.assertEqual(
            [item["id"] for item in section_b["questions"][:3]],
            ["b1_food_groups", "b1_other_crop", "b5_preparation"],
        )
        self.assertEqual(
            [item["source_id"] for item in section_b["questions"][:7]],
            ["B1", "B1.a", "B2", "B2.2", "B2.1", "B3", "B3.1"],
        )
        self.assertEqual(questions["b3_features"]["source_id"], "B4")
        self.assertEqual(questions["b4_structures"]["source_id"], "B5")
        answers = {"b5_preparation": "fully_tilled"}
        for question_id in (
            "b3_features", "b4_structures", "b4_1_width", "b4_2_contour",
            "b5_1_old_marks", "b5_2_extent", "b6_weeds",
            "b11_inputs", "b11_1_location", "b11_2_method", "b12_macrofauna",
        ):
            self.assertFalse(question_is_active(questions[question_id], answers), question_id)
        packages = score_survey(answers, [SUSTAINABLE])["packages"]
        for package_key in ("reduced_disturbance", "erosion_water", "soil_cover_fertility"):
            self.assertEqual(packages[package_key]["status"], "Failed")
            self.assertTrue(packages[package_key]["critical_failed"])
            self.assertEqual(packages[package_key]["score"], 0)

    def test_section_a_uses_controlled_choices_and_locked_identity_fields(self):
        survey = {item["id"]: item for item in all_questions_for_topics([])}
        self.assertEqual(survey["a8_gender"]["type"], "choice")
        self.assertEqual([item["value"] for item in survey["a8_gender"]["options"]], ["F", "M"])
        self.assertNotIn("a10_total", survey)
        self.assertEqual(survey["a7_gps"]["source_id"], "A7")
        self.assertEqual(survey["a7_gps"]["type"], "gps")
        self.assertFalse(survey["a7_gps"]["required"])
        self.assertIn("main plot", survey["a7_gps"]["help"])
        for question_id in ("a6_village", "a8_contact", "a8_group"):
            self.assertEqual(survey[question_id]["type"], "readonly")
            self.assertTrue(survey[question_id]["editable"])
        self.assertFalse(any(item["type"] == "text" for item in survey.values() if item["source_id"].startswith("A")))

    def test_village_and_group_edits_use_supplied_dropdown_options(self):
        survey = build_survey(
            [],
            {"village": "Current Village", "group": "Current Group", "phone": "0700000000"},
            editable_options={
                "a6_village": ["Another Village", "current village"],
                "a8_group": ["Another Group"],
            },
        )
        questions = {
            item["id"]: item
            for section in survey["sections"]
            for item in section["questions"]
        }
        self.assertEqual(
            [option["label"] for option in questions["a6_village"]["edit_options"]],
            ["Another Village", "Current Village"],
        )
        self.assertEqual(
            [option["label"] for option in questions["a8_group"]["edit_options"]],
            ["Another Group", "Current Group"],
        )
        self.assertNotIn("edit_options", questions["a8_contact"])

    def test_survey_has_one_optional_best_practice_photo_before_general_notes(self):
        for topics in ([], [SUSTAINABLE], [PIP], [KITCHEN], [FINANCIAL], [POULTRY],
                       [SUSTAINABLE, PIP, KITCHEN, FINANCIAL, POULTRY]):
            with self.subTest(topics=topics):
                questions = [item for section in build_survey(topics)["sections"] for item in section["questions"]]
                photos = [item for item in questions if item["type"] == "photos"]
                self.assertEqual(len(photos), 1)
                self.assertEqual([item['id'] for item in questions[-3:]],
                                 ['i4_photos', 'i5_general_gap', 'i6_general_recommendation'])
                self.assertEqual(photos[0]["id"], "i4_photos")
                self.assertFalse(photos[0]["required"])
                self.assertIn("best practice found", photos[0]["label"])
                self.assertIn("Maximum 1 photo", photos[0]["help"])

    def test_kitchen_food_inventory_has_one_source_choice_per_category(self):
        survey_sections = [section for section in SURVEY_SECTIONS if section["id"] == "D"]
        self.assertEqual(
            survey_sections[0]["intro"],
            "For each food group, indicate: own production, bought, both, or not consumed.",
        )
        self.assertNotIn("instruction", survey_sections[0])
        questions = {item["id"]: item for item in all_questions_for_topics([KITCHEN])}
        self.assertIn("D1. For each food group", questions["d1_dark_leafy"]["help"])
        d1_ids = [key for key in questions if key.startswith("d1_")]
        self.assertEqual(len(d1_ids), 8)
        for key in d1_ids[1:]:
            self.assertEqual(questions[key]["guide_parent"], "d1_dark_leafy")
        for key in d1_ids:
            self.assertEqual(
                [option["value"] for option in questions[key]["options"]],
                ["own_production", "bought", "both", "not_consumed"],
            )
        self.assertEqual(
            [option["label"] for option in questions["d5_structures"]["options"]],
            [
                "Keyhole wall/garden", "Raised bed edge", "Fencing",
                "vertical gardens", "sack/bucket /bag/tire gardening", "None of the above",
            ],
        )
        self.assertEqual(questions["d5_structures"]["exclusive_values"], ["none"])
        self.assertEqual(questions["d7_income"]["step_value"], 100)
        self.assertEqual(questions["d7_income"]["unit"], "UGX")

    def test_i1_is_removed_and_training_ranking_is_not_required(self):
        survey = build_survey([], training_history=[PIP, POULTRY])
        questions = {
            item["id"]: item
            for section in survey["sections"]
            for item in section["questions"]
        }
        self.assertNotIn("i1_training_ranking", questions)
        self.assertFalse(any(item["source_id"] == "I1" for item in questions.values()))
        self.assertIn("i2_change", questions)
        self.assertNotIn('i3_improve', questions)
        self.assertIn('i5_general_gap', questions)
        self.assertIn('i6_general_recommendation', questions)
        answers = complete_answers([])
        self.assertIsNone(validate_answers(answers, [], training_history=[PIP, POULTRY]))

    def test_d6_and_h1_3_match_the_revised_questionnaire(self):
        questions = {item["id"]: item for item in all_questions_for_topics([KITCHEN])}
        self.assertEqual(questions["d6_seed_storage"]["label"], "Is seed from this garden stored for the next season?")
        self.assertEqual(
            [option["label"] for option in questions["d6_seed_storage"]["options"]],
            ["Yes, storage container or hanging bundle visible", "Farmer says yes, nothing visible", "No"],
        )
        self.assertNotIn("h1_2_example", questions)
        self.assertEqual(questions["h1_3_practised"]["type"], "multi")
        self.assertEqual(questions["h1_3_practised"]["condition"], {
            "question": "h1_2_practised", "operator": "equals", "value": "yes",
        })
        answers = complete_answers([KITCHEN])
        visible_points = score_survey(answers, [KITCHEN])["trainings"][KITCHEN]["points_earned"]
        answers["d6_seed_storage"] = "claimed"
        claimed_points = score_survey(answers, [KITCHEN])["trainings"][KITCHEN]["points_earned"]
        self.assertEqual(visible_points - claimed_points, 2)

    def test_conditional_routing_notes_are_not_shown_in_question_labels(self):
        labels = [
            item["label"]
            for section in SURVEY_SECTIONS
            for item in section["questions"]
        ]
        self.assertFalse([label for label in labels if label.startswith("[If ")])

    def test_failure_comments_are_returned_only_for_failed_answers(self):
        answers = good_section_b_answers()
        self.assertEqual(collect_failure_comments(answers, [SUSTAINABLE]), [])

        answers.update({
            "b4_1_width": "half",
            "b6_weeds": "herbicide",
            "b10_3_chemical_change": "increased",
            "b12_macrofauna": 0,
        })
        failures = collect_failure_comments(answers, [SUSTAINABLE])
        self.assertEqual(
            [failure["source_id"] for failure in failures],
            ["B5.1", "B6", "B10.3", "B12"],
        )
        self.assertIn("incomplete", failures[0]["comment"])
        self.assertEqual(failures[0]["packages"], ["Erosion & water structures"])

    def test_failure_comments_handle_critical_gates_and_section_failures(self):
        section_b = good_section_b_answers()
        section_b["b1_food_groups"] = ["coffee", "barley"]
        failures = collect_failure_comments(section_b, [SUSTAINABLE])
        self.assertEqual(failures[0]["source_id"], "B1")
        self.assertIn("food and nutritional diversity", failures[0]["comment"])

        pip_failures = collect_failure_comments({"c1_map_drawn": "no"}, [PIP])
        self.assertEqual([failure["comment"] for failure in pip_failures], [
            "No household resource map has been drawn.",
        ])

    def test_never_using_chemical_pesticide_is_not_a_failure(self):
        answers = good_section_b_answers()
        for value in ("never_used", "no_prior_biopesticide"):
            with self.subTest(value=value):
                answers["b10_3_chemical_change"] = value
                self.assertIsNone(_score_b_item("b10_3_chemical_change", "pest_management", answers).points)
                self.assertFalse(any(
                    failure["source_id"] == "B10.3"
                    for failure in collect_failure_comments(answers, [SUSTAINABLE])
                ))

    def test_b10_wording_and_new_not_applicable_option(self):
        questions = {item["id"]: item for item in all_questions_for_topics([SUSTAINABLE])}
        self.assertEqual(
            questions["b10_1_damage"]["label"],
            "Randomly inspect 10 plants, how many show pest or disease damage?",
        )
        self.assertIn(
            {"value": "no_prior_biopesticide", "label": "Did not use bio-pesticide before"},
            questions["b10_3_chemical_change"]["options"],
        )

    def test_none_is_exclusive_in_observation_multiselects(self):
        answers = complete_answers([SUSTAINABLE])
        answers["b4_structures"] = ["none", "grass"]
        self.assertEqual(validate_answers(answers, [SUSTAINABLE]), "B5: 'None' cannot be combined with another answer.")

    def test_severe_damage_cannot_exceed_damaged_plants(self):
        answers = complete_answers([SUSTAINABLE])
        answers["b10_1_damage"] = 2
        answers["b10_2_severe"] = 3
        self.assertEqual(
            validate_answers(answers, [SUSTAINABLE]),
            "B10.2 cannot be greater than the number of damaged plants in B10.1.",
        )

    def test_macrofauna_requires_a_non_negative_whole_number(self):
        answers = complete_answers([SUSTAINABLE])
        answers["b12_macrofauna"] = 2.5
        self.assertEqual(validate_answers(answers, [SUSTAINABLE]), "Enter a whole number for B12.")

    def test_b13_unit_questions_share_the_amount_guide_screen(self):
        questions = {item["id"]: item for item in all_questions_for_topics([SUSTAINABLE])}
        self.assertEqual(questions["b13_unit"]["guide_parent"], "b13_synthetic_fertilizer")
        self.assertEqual(questions["b13_unit_other"]["guide_parent"], "b13_synthetic_fertilizer")
        self.assertTrue(question_is_active(questions["b13_unit"], {"b13_synthetic_fertilizer": ""}))

    def test_household_counts_are_non_negative_whole_numbers(self):
        answers = complete_answers([])
        answers.update({"a10_male": 2, "a10_female": 2.5})
        self.assertEqual(validate_answers(answers, []), "Enter a whole number for A10.3.")
        answers.update({"a10_male": -1, "a10_female": 3})
        self.assertEqual(validate_answers(answers, []), "Enter a non-negative number for A10.2.")

    def test_all_count_and_currency_fields_reject_decimals(self):
        for topics, question_id, source_id in (
            ([KITCHEN], "d4_unhealthy", "D4"),
            ([FINANCIAL], "e5_savings", "E5"),
        ):
            with self.subTest(source_id=source_id):
                answers = complete_answers(topics)
                answers[question_id] = 1.5
                self.assertEqual(validate_answers(answers, topics), f"Enter a whole number for {source_id}.")

    def test_e5_savings_uses_steps_of_one_hundred_ugx(self):
        questions = {item["id"]: item for item in all_questions_for_topics([FINANCIAL])}
        self.assertEqual(questions["e5_savings"]["step_value"], 100)
        self.assertTrue(questions["e5_savings"]["carry_forward"])
        self.assertNotIn("e5_savings_share", questions)
        answers = complete_answers([FINANCIAL])
        answers["e5_savings"] = 1050
        self.assertEqual(validate_answers(answers, [FINANCIAL]), "E5 must be entered in steps of 100.")
        answers["e5_savings"] = 1100
        self.assertIsNone(validate_answers(answers, [FINANCIAL]))

    def test_financial_record_questions_follow_the_new_gate_and_scoring_table(self):
        questions = {item["id"]: item for item in all_questions_for_topics([FINANCIAL])}
        self.assertEqual(
            [option["value"] for option in questions["e1_budget"]["options"]],
            ["complete", "incomplete", "claimed", "none"],
        )
        self.assertTrue(question_is_active(questions["e1_frequency"], {"e1_budget": "complete"}))
        self.assertFalse(question_is_active(questions["e1_frequency"], {"e1_budget": "claimed"}))
        self.assertTrue(question_is_active(
            questions["e1_income_change"], {"e1_budget": "complete", "e1_12_months": "yes"},
        ))
        self.assertFalse(question_is_active(
            questions["e1_income_change"], {"e1_budget": "complete", "e1_12_months": "no"},
        ))
        self.assertEqual(
            [option["value"] for option in questions["e2_decisions"]["options"]],
            ["involved", "informed", "not_involved", "single"],
        )
        self.assertNotIn("e7_records", questions)
        self.assertNotIn("e8_book", questions)
        self.assertNotIn("e8_1_frequency", questions)
        self.assertEqual(questions["e8_2_help"]["source_id"], "E7")
        self.assertNotIn('e9_gap', questions)
        self.assertNotIn('e10_advice', questions)
        self.assertEqual(questions['i5_general_gap']['source_id'], 'I5')
        self.assertEqual(questions['i6_general_recommendation']['source_id'], 'I6')
        self.assertNotIn("e12_photos", questions)
        self.assertTrue(question_is_active(questions["e8_2_help"], {"e1_budget": "complete"}))
        self.assertFalse(question_is_active(questions["e8_2_help"], {"e1_budget": "claimed"}))
        scored_answers = {
            "e1_budget": "incomplete", "e1_frequency": "gaps", "e1_12_months": "yes",
            "e1_income_change": "same", "e2_decisions": "involved", "e3_within_means": "yes",
            "e4_invested": "yes", "e4_1_investments": ["Farming"], "e5_savings": 100,
            "e6_saving_place": "home",
        }
        result = score_survey(scored_answers, [FINANCIAL])["trainings"][FINANCIAL]
        self.assertEqual(result["points_earned"], 14)
        self.assertEqual(result["points_available"], 18)
        self.assertFalse(result["critical_failed"])
        neutral = score_survey(dict(scored_answers, e2_decisions="informed"), [FINANCIAL])["trainings"][FINANCIAL]
        self.assertEqual(neutral["points_earned"], 13)
        failed = score_survey(dict(scored_answers, e2_decisions="not_involved"), [FINANCIAL])["trainings"][FINANCIAL]
        self.assertEqual(failed["points_earned"], 12)
        critical = dict(scored_answers, e1_income_change="decrease")
        self.assertTrue(score_survey(critical, [FINANCIAL])["trainings"][FINANCIAL]["critical_failed"])

    def test_e5_amount_is_carried_forward(self):
        survey = build_survey(
            [FINANCIAL], previous_answers={"e5_savings": 25000, "e5_savings_share": 12.5},
        )
        questions = {item["id"]: item for section in survey["sections"] for item in section["questions"]}
        self.assertEqual(questions["e5_savings"]["prefill"], "25000")
        self.assertNotIn("e5_savings_share", questions)

    def test_b13_saves_a_quantity_unit_and_optional_custom_unit(self):
        questions = {item["id"]: item for item in all_questions_for_topics([SUSTAINABLE])}
        self.assertFalse(questions["b13_synthetic_fertilizer"].get("integer", False))
        self.assertEqual(
            [option["label"] for option in questions["b13_unit"]["options"]],
            ["Kilogram", "Liter", "Bag", "Basin", "Other (free text)"],
        )
        answers = complete_answers([SUSTAINABLE])
        answers.update({"b13_synthetic_fertilizer": 2.5, "b13_unit": ""})
        self.assertEqual(validate_answers(answers, [SUSTAINABLE]), "Answer B13.1: Unit used for the synthetic fertilizer amount.")
        answers.update({"b13_unit": "other", "b13_unit_other": ""})
        self.assertEqual(validate_answers(answers, [SUSTAINABLE]), "Answer B13.1a: Specify the other unit.")
        answers["b13_unit_other"] = "Jerrycan"
        self.assertIsNone(validate_answers(answers, [SUSTAINABLE]))

    def test_b14_saves_an_amount_unit_and_optional_custom_unit(self):
        questions = {item["id"]: item for item in all_questions_for_topics([SUSTAINABLE])}
        self.assertEqual(questions["b14_manure_loads"]["label"], "Amount of manure or compost applied last season")
        self.assertFalse(questions["b14_manure_loads"].get("integer", False))
        self.assertEqual(questions["b14_unit"]["guide_parent"], "b14_manure_loads")
        self.assertEqual(questions["b14_unit_other"]["guide_parent"], "b14_manure_loads")
        self.assertNotIn("locked_to", questions["b14_unit"])
        self.assertNotIn("locked_to", questions["b14_unit_other"])
        self.assertEqual(questions["b14_unit_other"]["condition"], {
            "question": "b14_unit", "operator": "equals", "value": "other",
        })
        answers = complete_answers([SUSTAINABLE])
        answers.update({
            "b13_unit": "other", "b13_unit_other": "Jerrycan",
            "b14_manure_loads": 2.5, "b14_unit": "liter", "b14_unit_other": "Wheelbarrow-load",
        })
        self.assertIsNone(validate_answers(answers, [SUSTAINABLE]))

    def test_a8_5_collects_birth_year_and_calculates_age_and_group(self):
        questions = {item["id"]: item for item in all_questions_for_topics([])}
        self.assertNotIn("a8_age_group", questions)
        self.assertEqual(questions["a8_birth_year"]["source_id"], "A8.5")
        self.assertEqual(questions["a8_birth_year"]["type"], "choice")
        self.assertEqual(age_from_birth_year("2000", date(2035, 9, 9)), 35)
        self.assertEqual(age_group_from_birth_year("2000", date(2035, 9, 9)), "Youth")
        self.assertEqual(age_group_from_birth_year("1999", date(2035, 9, 9)), "Adult")
        self.assertEqual(age_group_from_birth_year("1975", date(2035, 9, 9)), "Elder")
        answers = complete_answers([])
        answers["a8_birth_year"] = "not-a-year"
        self.assertEqual(validate_answers(answers, []), "Select a valid year of birth for A8.5.")

    def test_b4_2_uses_observable_plant_count_wording(self):
        questions = {item["id"]: item for item in all_questions_for_topics([SUSTAINABLE])}
        self.assertEqual(
            [option["label"] for option in questions["b3_2_roots"]["options"]],
            ["Isolated - 1 or 2 plants", "3 or more plants"],
        )

    def test_b8_fuses_presence_arrangement_and_underplanting_into_one_multi_select(self):
        questions = {item["id"]: item for item in all_questions_for_topics([SUSTAINABLE])}
        item = questions["b8_trees"]
        self.assertEqual(item["type"], "multi")
        self.assertNotIn("b8_1_under", questions)
        self.assertNotIn("b8_2_arrangement", questions)
        self.assertEqual(
            [option["label"] for option in item["options"]],
            [
                "Along the plot boundary", "Near the homestead / compound",
                "Interspersed among the crops (intercropped)", "In a dedicated woodlot or block",
                "Something planted directly next to or underneath the trees", "Other",
                "No trees or shrubs present (select only if none of the above apply)",
            ],
        )
        self.assertEqual(item["exclusive_values"], ["none"])
        for selected, expected in (
            (["boundary"], (2, 2, 1)),
            (["compound", "underplanting"], (2, 0, 2)),
            (["woodlot", "other"], (2, 2, 1)),
            (["compound", "other"], (2, 0, 1)),
            (["none"], (0, None, None)),
        ):
            with self.subTest(selected=selected):
                answers = {"b8_trees": selected}
                actual = tuple(
                    _score_b_item(question_id, "crop_diversification", answers).points
                    for question_id in ("b8_trees", "b8_2_arrangement", "b8_1_under")
                )
                self.assertEqual(actual, expected)
        answers = complete_answers([SUSTAINABLE])
        answers["b8_trees"] = ["none", "boundary"]
        self.assertEqual(validate_answers(answers, [SUSTAINABLE]), "B8: 'None' cannot be combined with another answer.")
        self.assertEqual(questions["b10_pest_method"]["label"], "Which pest-management method can be observed?")

    def test_revised_plot_share_questions_have_four_ordered_choices(self):
        section_b = next(section for section in SURVEY_SECTIONS if section["id"] == "B")
        questions = {item["id"]: item for item in section_b["questions"]}
        self.assertEqual(
            [item["source_id"] for item in section_b["questions"][:5]],
            ["B1", "B1.a", "B2", "B2.2", "B2.1"],
        )
        self.assertEqual(
            [option["value"] for option in questions["b5_2_extent"]["options"]],
            ["whole", "most", "half", "less_than_half"],
        )
        self.assertEqual(
            [option["value"] for option in questions["b4_1_width"]["options"]],
            ["full", "most", "half", "less_than_half"],
        )
        for question_id, pass_value in (("b5_2_extent", "whole"), ("b4_1_width", "full")):
            base_answers = {"b5_preparation": "minimum", "b4_structures": ["grass"]}
            with self.subTest(question_id=question_id):
                points = []
                for value in (pass_value, "most", "half", "less_than_half"):
                    answers = {**base_answers, question_id: value}
                    points.append(_score_b_item(question_id, "reduced_disturbance", answers).points)
                self.assertEqual(points, [2, 1, 0, 0])

    def test_b13_quantity_and_unit_are_carried_into_the_next_followup(self):
        survey = build_survey(
            [SUSTAINABLE],
            previous_answers={
                "b13_synthetic_fertilizer": 2.5,
                "b13_unit": "other",
                "b13_unit_other": "Jerrycan",
            },
        )
        questions = {item["id"]: item for section in survey["sections"] for item in section["questions"]}
        self.assertEqual(questions["b13_synthetic_fertilizer"]["prefill"], "2.5")
        self.assertEqual(questions["b13_unit"]["prefill"], "other")
        self.assertEqual(questions["b13_unit_other"]["prefill"], "Jerrycan")

    def test_good_walkthrough_matches_document_package_totals(self):
        result = score_survey(good_section_b_answers(), [BIO_INPUTS, SUSTAINABLE, SWC])
        packages = result["packages"]
        self.assertEqual(packages["crop_diversification"]["points_earned"], 15)
        self.assertEqual(packages["erosion_water"]["points_earned"], 16)
        self.assertEqual(packages["soil_cover_fertility"]["points_earned"], 20)
        self.assertEqual(packages["pest_management"]["points_earned"], 14)
        self.assertEqual(packages["reduced_disturbance"]["points_earned"], 8)
        self.assertEqual(result["breadth"], {"achieved": 5, "total": 5})
        self.assertEqual(result["depth"], 93.0)
        self.assertEqual(result["household_outcome"]["code"], "A")
        self.assertTrue(all(item["next_action"] == "none" for item in result["trainings"].values()))

    def test_critical_training_is_included_in_depth_and_requires_retraining(self):
        answers = good_section_b_answers()
        answers.update({
            "b4_1_width": "partial", "b4_2_contour": "unsure",
            "b5_1_old_marks": "visible", "b5_2_extent": "part", "b6_weeds": "few_full",
            "b7_arrangement": "single", "b8_trees": ["compound"],
            "b9_traces": "unidentified", "b9_1_farmer": "no",
            "b10_pest_method": "synthetic",
            "b11_1_location": "section", "b12_macrofauna": 2,
        })
        result = score_survey(answers, [BIO_INPUTS, SUSTAINABLE, SWC])
        self.assertEqual(result["packages"]["pest_management"]["status"], "Failed")
        self.assertTrue(result["packages"]["pest_management"]["critical_failed"])
        self.assertEqual(result["breadth"], {"achieved": 4, "total": 5})
        self.assertEqual(result["depth"], 37.0)
        self.assertEqual(result["household_outcome"]["code"], "B")
        self.assertEqual(result["trainings"][BIO_INPUTS]["next_action"], "ct")

    def test_next_action_uses_the_new_score_bands(self):
        self.assertEqual(_recommended_action({"score": 100, "critical_failed": True}), "ct")
        self.assertEqual(_recommended_action({"score": 29.9, "critical_failed": False}), "ct")
        self.assertEqual(_recommended_action({"score": 30, "critical_failed": False}), "followup_3")
        self.assertEqual(_recommended_action({"score": 49.9, "critical_failed": False}), "followup_3")
        self.assertEqual(_recommended_action({"score": 50, "critical_failed": False}), "followup_1")
        self.assertEqual(_recommended_action({"score": 69.9, "critical_failed": False}), "followup_1")
        self.assertEqual(_recommended_action({"score": 70, "critical_failed": False}), "none")

    def test_financial_result_uses_same_status_and_followup_thresholds(self):
        answers = {
            "e1_budget": "complete", "e1_frequency": "monthly", "e1_12_months": "yes",
            "e1_income_change": "increase", "e2_decisions": "involved", "e3_within_means": "yes",
            "e4_invested": "yes", "e4_1_investments": ["Farming"], "e5_savings": 10000,
            "e6_saving_place": "bank",
        }
        result = score_survey(answers, [FINANCIAL])["trainings"][FINANCIAL]
        self.assertEqual(result["score"], 100)
        self.assertEqual(result["status"], "Achieved")
        self.assertEqual(result["next_action"], "none")


if __name__ == "__main__":
    unittest.main()
