"""Aggregate, privacy-preserving analysis of saved follow-up questionnaires."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from statistics import mean, median
from typing import Any

from followup_survey import (
    PACKAGE_ITEMS,
    PACKAGE_TITLES,
    SURVEY_SECTIONS,
    TRAINING_PACKAGES,
    TRAINING_TOPICS,
    collect_critical_failure_comments,
    score_package_question,
)


SCORED_STATUSES = {"Achieved", "Partial", "Failed"}
VISIT_MODES = {"latest", "first", "average"}
RESULT_STATUSES = SCORED_STATUSES
PRIVATE_QUESTION_IDS = {"a0_shared_person"}


def _percent(part: int | float, total: int | float) -> float:
    return round(part / total * 100, 1) if total else 0.0


def _quantile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return round(ordered[lower] * (1 - weight) + ordered[upper] * weight, 1)


def _chunks(values: list[int], size: int = 400):
    for offset in range(0, len(values), size):
        yield values[offset:offset + size]


def _not_blank(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    return True


def read_questionnaire_filters(values) -> dict[str, str]:
    mode = values.get("mode", "latest").strip()
    view = values.get("view", "all").strip()
    status = values.get("status", "").strip()
    return {
        "date_from": values.get("date_from", "").strip(),
        "date_to": values.get("date_to", "").strip(),
        "cbf": values.get("cbf", "").strip(),
        "group": values.get("group", "").strip(),
        "topic": values.get("topic", "").strip(),
        "status": status if status in RESULT_STATUSES else "",
        "mode": mode if mode in VISIT_MODES else "latest",
        "view": view if view in {"all", "single"} else "all",
        "package": values.get("package", "").strip() if values.get("package", "").strip() in PACKAGE_TITLES else "",
        "question": values.get("question", "").strip(),
    }


def _assessment_scope(connection, filters: dict[str, str]) -> list[dict[str, Any]]:
    where = ["r.dataset='training'", "r.archived_at IS NULL"]
    params: list[Any] = []
    for key, column in (("date_from", "e.event_date >= ?"), ("date_to", "e.event_date <= ?")):
        if filters[key]:
            where.append(column)
            params.append(filters[key])
    for key, column in (("cbf", "e.cbf_name"), ("group", "r.group_name")):
        if filters[key]:
            where.append(f"{column}=?")
            params.append(filters[key])
    if filters["topic"] in TRAINING_TOPICS:
        where.append(
            "EXISTS (SELECT 1 FROM field_event_entries se "
            "JOIN followup_responses sr ON sr.event_entry_id=se.id "
            "WHERE se.event_id=e.id AND sr.topic=?)"
        )
        params.append(filters["topic"])
    if filters["status"]:
        where.append(
            "EXISTS (SELECT 1 FROM field_event_entries se "
            "JOIN followup_responses sr ON sr.event_entry_id=se.id "
            "WHERE se.event_id=e.id AND sr.result_status=?)"
        )
        params.append(filters["status"])
    rows = [dict(row) for row in connection.execute(
        f"""SELECT a.id AS assessment_id, a.event_id, a.record_id,
                   a.rvo_passed, a.project_passed, a.household_outcome,
                   a.breadth_achieved, a.breadth_total, a.depth,
                   a.questionnaire_version, e.event_date, e.cbf_name,
                   r.group_name, r.sex, r.age_group
            FROM followup_assessments a
            JOIN field_events e ON e.id=a.event_id
            JOIN records r ON r.id=a.record_id
            WHERE {' AND '.join(where)}
            ORDER BY e.event_date, e.id""",
        params,
    ).fetchall()]
    if filters["mode"] == "average":
        return rows
    selected: dict[int, dict[str, Any]] = {}
    for row in rows:
        if filters["mode"] == "first":
            selected.setdefault(row["record_id"], row)
        else:
            selected[row["record_id"]] = row
    return list(selected.values())


def _load_responses(connection, event_ids: list[int], topic: str = "") -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for batch in _chunks(event_ids):
        marks = ",".join("?" for _ in batch)
        params: list[Any] = list(batch)
        topic_clause = ""
        if topic in TRAINING_TOPICS:
            topic_clause = " AND fr.topic=?"
            params.append(topic)
        rows.extend(dict(row) for row in connection.execute(
            f"""SELECT fr.*, fee.event_id, fe.event_date
                FROM followup_responses fr
                JOIN field_event_entries fee ON fee.id=fr.event_entry_id
                JOIN field_events fe ON fe.id=fee.event_id
                WHERE fee.event_id IN ({marks}){topic_clause}
                ORDER BY fe.event_date, fee.event_id, fr.id""",
            params,
        ).fetchall())
    return rows


def _load_packages(connection, assessment_ids: list[int], topic: str = "") -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    allowed = set(TRAINING_PACKAGES.get(topic, [])) if topic in TRAINING_TOPICS else None
    for batch in _chunks(assessment_ids):
        marks = ",".join("?" for _ in batch)
        for row in connection.execute(
            f"""SELECT p.*, a.event_id, a.record_id, e.event_date
                FROM followup_package_results p
                JOIN followup_assessments a ON a.id=p.assessment_id
                JOIN field_events e ON e.id=a.event_id
                WHERE p.assessment_id IN ({marks}) ORDER BY e.event_date, p.id""",
            batch,
        ).fetchall():
            item = dict(row)
            if allowed is None or item["package_key"] in allowed:
                rows.append(item)
    return rows


def _question_catalog() -> tuple[dict[str, dict[str, Any]], dict[str, int]]:
    catalog: dict[str, dict[str, Any]] = {}
    order: dict[str, int] = {}
    position = 0
    for section in SURVEY_SECTIONS:
        for item in section["questions"]:
            catalog[item["id"]] = {**item, "section": section["title"], "section_id": section["id"]}
            order[item["id"]] = position
            position += 1
    return catalog, order


def _event_answers(response_rows: list[dict[str, Any]]) -> dict[int, dict[str, dict[str, Any]]]:
    by_event: dict[int, dict[str, dict[str, Any]]] = defaultdict(dict)
    for row in response_rows:
        try:
            payload = json.loads(row["answers"] or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        for question_id, stored in payload.items():
            if isinstance(stored, dict) and "answer" in stored:
                by_event[row["event_id"]].setdefault(question_id, stored)
            else:
                by_event[row["event_id"]].setdefault(question_id, {
                    "source_id": question_id, "question": question_id,
                    "type": "text", "answer": stored,
                })
    return by_event


def _display_value(value: Any, question: dict[str, Any]) -> str:
    options = {str(item["value"]): item["label"] for item in question.get("options", [])}
    return str(options.get(str(value), value if value not in {None, ""} else "Not answered"))


def _question_distribution(
    question: dict[str, Any], entries: list[dict[str, Any]],
) -> dict[str, Any]:
    values = [entry.get("answer") for entry in entries if _not_blank(entry.get("answer"))]
    answered = len(values)
    question_type = question.get("type", entries[0].get("type", "text") if entries else "text")
    result: dict[str, Any] = {
        "type": question_type,
        "answered": answered,
        "rows": [],
        "numeric": None,
        "note": "",
    }
    counts: Counter[str] = Counter()
    denominator = answered
    if question.get("private_values"):
        if answered:
            counts["Response recorded"] = answered
        result["note"] = "Individual identifiers are counted but never displayed."
    elif question_type in {"multi", "ranking", "training_list"}:
        for value in values:
            selected = value if isinstance(value, list) else [value]
            counts.update(_display_value(item, question) for item in selected if _not_blank(item))
        result["note"] = "Multiple answers can be selected, so percentages may total more than 100%."
    elif question_type in {"number", "calculated"}:
        numbers = []
        for value in values:
            try:
                numbers.append(float(value))
            except (TypeError, ValueError):
                pass
        if numbers:
            denominator = len(numbers)
            result["numeric"] = {
                "average": round(mean(numbers), 1), "median": round(median(numbers), 1),
                "minimum": round(min(numbers), 1), "maximum": round(max(numbers), 1),
                "unit": question.get("unit", ""),
            }
            low, high = min(numbers), max(numbers)
            if low == high:
                counts[f"{low:g}"] = len(numbers)
            else:
                width = (high - low) / 5
                for number in numbers:
                    index = min(4, int((number - low) / width))
                    start, end = low + index * width, low + (index + 1) * width
                    counts[f"{start:g}–{end:g}"] += 1
    elif question_type == "photos":
        if answered:
            counts["Photo recorded"] = answered
    elif question_type == "gps":
        if answered:
            counts["Location recorded"] = answered
    elif question_type in {"textarea", "text"}:
        if answered:
            counts["Response recorded"] = answered
        result["note"] = "Free-text answers are counted but not displayed, keeping this page aggregate-only."
    else:
        counts.update(_display_value(value, question) for value in values)
    result["rows"] = [
        {"label": label, "count": count, "percent": _percent(count, denominator)}
        for label, count in counts.most_common()
    ]
    return result


def _package_question_scoring(
    question_id: str, package: str,
    answers_by_event: dict[int, dict[str, dict[str, Any]]], event_ids: set[int],
) -> dict[str, Any]:
    points = 0.0
    available = 0
    scored_answers = 0
    critical_failures = 0
    for event_id in event_ids:
        stored = answers_by_event.get(event_id, {})
        answer = stored.get(question_id, {}).get("answer")
        if not _not_blank(answer):
            continue
        raw_answers = {key: entry.get("answer") for key, entry in stored.items()}
        result = score_package_question(question_id, package, raw_answers)
        if result.points is not None:
            points += result.points
            available += 2
            scored_answers += 1
        if result.critical:
            critical_failures += 1
    return {
        "score_rate": _percent(points, available) if available else None,
        "scored_answers": scored_answers,
        "critical_failures": critical_failures,
        "has_score_rule": question_id in PACKAGE_ITEMS.get(package, ()) or (
            question_id in {"b2_1_mulch", "b2_1_living"}
            and package in {"erosion_water", "soil_cover_fertility"}
        ),
    }


def _performance_rows(rows: list[dict[str, Any]], key: str, title: str) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[str(row[key])].append(row)
    result = []
    for value, items in grouped.items():
        scores = [float(item["score"] if "score" in item else item["adoption_rate"] or 0) for item in items]
        statuses = Counter(item.get("result_status") for item in items)
        result.append({
            "key": value,
            "title": str(items[0].get(title) or value),
            "count": len(items),
            "beneficiaries": len({item.get("record_id") for item in items}),
            "average": round(mean(scores), 1) if scores else None,
            "median": round(median(scores), 1) if scores else None,
            "achieved": statuses["Achieved"],
            "partial": statuses["Partial"],
            "failed": statuses["Failed"],
            "pass_rate": _percent(statuses["Achieved"], len(items)),
            "critical": sum(bool(item.get("critical_failed")) for item in items),
        })
    return sorted(result, key=lambda item: (-item["count"], item["title"].casefold()))


def _profile_data(
    rows: list[dict[str, Any]], axes: list[tuple[str, str]], value_key: str,
    mode: str,
) -> dict[str, Any]:
    grouped: dict[int, dict[str, list[tuple[str, int, float]]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        score = row.get(value_key)
        if score is None:
            continue
        grouped[int(row["record_id"])][str(row["topic"] if "topic" in row else row["package_key"])].append(
            (str(row["event_date"]), int(row["event_id"]), float(score))
        )
    profiles = []
    for values_by_axis in grouped.values():
        values = []
        for axis, _label in axes:
            candidates = values_by_axis.get(axis, [])
            if not candidates:
                values.append(None)
            elif mode == "average":
                values.append(round(mean(item[2] for item in candidates), 1))
            else:
                selected = sorted(candidates)[0 if mode == "first" else -1]
                values.append(round(selected[2], 1))
        if any(value is not None for value in values):
            profiles.append(values)
    summaries = []
    for index, (_axis, label) in enumerate(axes):
        values = [profile[index] for profile in profiles if profile[index] is not None]
        summaries.append({
            "label": label, "count": len(values),
            "p25": _quantile(values, .25), "median": _quantile(values, .5), "p75": _quantile(values, .75),
        })
    return {
        "axes": [{"key": key, "label": label} for key, label in axes],
        "profiles": profiles,
        "summary": summaries,
    }


def build_questionnaire_analysis(connection, filters: dict[str, str]) -> dict[str, Any]:
    assessments = _assessment_scope(connection, filters)
    event_ids = [row["event_id"] for row in assessments]
    assessment_ids = [row["assessment_id"] for row in assessments]
    response_rows = _load_responses(connection, event_ids, filters["topic"]) if event_ids else []
    package_rows = _load_packages(connection, assessment_ids, filters["topic"]) if assessment_ids else []
    package_event_ids = {
        row["event_id"] for row in package_rows if row["package_key"] == filters["package"]
    } if filters["package"] else set(event_ids)
    if filters["status"]:
        response_rows = [row for row in response_rows if row.get("result_status") == filters["status"]]
        package_rows = [row for row in package_rows if row.get("result_status") == filters["status"]]
    if filters["package"]:
        package_event_ids.intersection_update(row["event_id"] for row in response_rows)
    answers_by_event = _event_answers(response_rows)

    scored_rows = [row for row in response_rows if row.get("result_status") in SCORED_STATUSES]
    scores = [float(row["adoption_rate"]) for row in scored_rows]
    achieved = sum(row["result_status"] == "Achieved" for row in scored_rows)
    critical_events = {row["event_id"] for row in scored_rows if row.get("critical_failed")}
    actions = sum(row.get("next_action") not in {None, "", "none"} for row in scored_rows)
    overview = {
        "questionnaires": len(event_ids),
        "beneficiaries": len({row["record_id"] for row in response_rows}),
        "assessments": len(scored_rows),
        "average_score": round(mean(scores), 1) if scores else None,
        "pass_rate": _percent(achieved, len(scored_rows)),
        "critical_visits": len(critical_events),
        "actions": actions,
    }

    outcome_counts = Counter(row.get("household_outcome") or "Not calculated" for row in assessments)
    outcome_labels = {
        "A": "Strong adopter", "B": "Compliant, gaps remain", "C": "RVO-compliant",
        "D": "Below both bars", "Not calculated": "Not calculated",
    }
    outcomes = [
        {"code": code, "label": outcome_labels.get(code, code), "count": count,
         "percent": _percent(count, len(assessments))}
        for code, count in outcome_counts.most_common()
    ]
    months = Counter(row["event_date"][:7] for row in assessments if row.get("event_date"))
    max_month = max(months.values(), default=1)
    timeline = [
        {"month": month, "count": count, "width": round(count / max_month * 100, 1)}
        for month, count in sorted(months.items())
    ]

    catalog, order = _question_catalog()
    question_entries: dict[str, list[dict[str, Any]]] = defaultdict(list)
    stored_meta: dict[str, dict[str, Any]] = {}
    for event_id, payload in answers_by_event.items():
        if event_id not in package_event_ids:
            continue
        for question_id, entry in payload.items():
            if filters["package"] and filters["package"] not in catalog.get(question_id, {}).get("packages", []):
                continue
            question_entries[question_id].append(entry)
            stored_meta.setdefault(question_id, entry)
    question_ids = (
        [question_id for question_id, meta in catalog.items()
         if filters["package"] in meta.get("packages", [])]
        if filters["package"] else list(catalog) + [
            question_id for question_id in question_entries if question_id not in catalog
        ]
    )
    questions = []
    for question_id in question_ids:
        entries = question_entries.get(question_id, [])
        meta = catalog.get(question_id, {})
        stored = stored_meta.get(question_id, {})
        questions.append({
            "id": question_id,
            "source_id": meta.get("source_id") or stored.get("source_id") or question_id,
            "label": meta.get("label") or stored.get("question") or question_id,
            "type": meta.get("type") or stored.get("type") or "text",
            "section": meta.get("section") or "Earlier questionnaire",
            "private_values": not meta or question_id in PRIVATE_QUESTION_IDS
            or (meta.get("type") or stored.get("type")) == "readonly",
            "response_count": sum(_not_blank(entry.get("answer")) for entry in entries),
            "_order": order.get(question_id, 10000),
        })
    questions.sort(key=lambda item: (item["_order"], item["source_id"], item["label"]))
    selected_question_id = (
        filters["question"] if filters["view"] == "single" and filters["question"] in question_ids else ""
    )
    if not selected_question_id and questions and filters["view"] == "single":
        selected_question_id = next(
            (item["id"] for item in questions if item["source_id"].startswith("B")),
            questions[0]["id"],
        )
    selected_question = next((item for item in questions if item["id"] == selected_question_id), None)
    distribution = None
    if selected_question:
        meta = {**catalog.get(selected_question_id, {}), **selected_question}
        distribution = _question_distribution(
            meta, question_entries.get(selected_question_id, []),
        )
    selected_scoring = (
        _package_question_scoring(selected_question_id, filters["package"], answers_by_event, package_event_ids)
        if selected_question and filters["package"] else None
    )
    question_results = [
        {
            "question": question,
            "distribution": _question_distribution(
                {**catalog.get(question["id"], {}), **question},
                question_entries.get(question["id"], []),
            ),
            "scoring": _package_question_scoring(
                question["id"], filters["package"], answers_by_event, package_event_ids,
            ) if filters["package"] else None,
        }
        for question in questions
    ] if filters["view"] == "all" else []
    question_sections: list[dict[str, Any]] = []
    for item in question_results:
        section = item["question"]["section"]
        if not question_sections or question_sections[-1]["title"] != section:
            question_sections.append({"title": section, "items": []})
        question_sections[-1]["items"].append(item)

    failure_counts: Counter[tuple[str, str]] = Counter()
    allowed_failure_titles = None
    if filters["topic"] in TRAINING_TOPICS:
        allowed_failure_titles = {filters["topic"]}
        allowed_failure_titles.update(PACKAGE_TITLES[key] for key in TRAINING_PACKAGES.get(filters["topic"], []))
    for payload in answers_by_event.values():
        raw = {key: value.get("answer") for key, value in payload.items()}
        for finding in collect_critical_failure_comments(raw):
            if allowed_failure_titles and not allowed_failure_titles.intersection(finding.get("packages", [])):
                continue
            failure_counts[(finding["source_id"], finding["comment"])] += 1
    failures = [
        {"source_id": source_id, "comment": comment, "count": count,
         "percent": _percent(count, len(event_ids))}
        for (source_id, comment), count in failure_counts.most_common(8)
    ]

    training_rows = _performance_rows(scored_rows, "topic", "topic")
    package_performance = _performance_rows(package_rows, "package_key", "package_title")
    training_axes = [(topic, _short_topic(topic)) for topic in TRAINING_TOPICS]
    package_axes = [(key, title) for key, title in PACKAGE_TITLES.items()]
    spider = {
        "training": _profile_data(response_rows, training_axes, "adoption_rate", filters["mode"]),
        "package": _profile_data(package_rows, package_axes, "score", filters["mode"]),
    }

    options = {
        "cbfs": [row[0] for row in connection.execute(
            "SELECT DISTINCT cbf_name FROM field_events WHERE event_type='followup' "
            "AND TRIM(COALESCE(cbf_name,''))<>'' ORDER BY cbf_name"
        ).fetchall()],
        "groups": [row[0] for row in connection.execute(
            "SELECT DISTINCT group_name FROM records WHERE dataset='training' AND archived_at IS NULL "
            "AND TRIM(COALESCE(group_name,''))<>'' ORDER BY group_name"
        ).fetchall()],
        "topics": list(TRAINING_TOPICS),
        "packages": [{"key": key, "title": title} for key, title in PACKAGE_TITLES.items()],
    }
    return {
        "overview": overview,
        "outcomes": outcomes,
        "timeline": timeline,
        "questions": questions,
        "selected_question": selected_question,
        "distribution": distribution,
        "selected_scoring": selected_scoring,
        "question_results": question_results,
        "question_sections": question_sections,
        "selected_package_title": PACKAGE_TITLES.get(filters["package"], ""),
        "package_visit_count": len(package_event_ids),
        "training_results": training_rows,
        "package_results": package_performance,
        "failures": failures,
        "spider": spider,
        "options": options,
    }


def _short_topic(topic: str) -> str:
    return {
        "Household Resource Mapping (PIP)": "PIP",
        "Sustainable/Regenerative Agriculture": "Sustainable",
        "SWC": "SWC",
        "Tree planting/Agroforestry": "Agroforestry",
        "Bio-inputs training": "Bio-inputs",
        "Kitchen garden Establishment and Vegetable growing": "Kitchen garden",
        "Financial Literacy": "Financial",
        "Poultry Mgt and Vaccination": "Poultry",
    }.get(topic, topic)
