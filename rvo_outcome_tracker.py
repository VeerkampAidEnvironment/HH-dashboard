"""RVO targets mapped to saved questionnaire evidence, without repeat counts."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from followup_survey import CASH_ONLY_CROPS, CROP_GROUPS, FINANCIAL, KITCHEN, POULTRY


COVERAGE = json.loads((Path(__file__).parent / 'data/rvo_outcome_coverage.json').read_text(encoding='utf-8'))
# Thresholds below are explicit reporting rules. Workbook coverage alone does not
# define achievement thresholds, and a proxy must never become a proven outcome.
RULES = [
    ('D1', 555, 'households', ('kitchen',), 'Kitchen gardens implemented',
     'Saved kitchen-garden result is Achieved (score ≥50%, no critical failure).',
     'Current scoring also includes D5 garden structures.'),
    ('D3', 1200, 'farmers', ('agroforestry',), 'Diversified agroforestry observed',
     'B1 has at least 3 eligible food crops across 2 food groups, B7 is mixed cropping, and B8 shows boundary, intercropped or woodlot trees.',
     'Current B8 includes tree arrangement. Historical B8.2 is also supported.'),
    ('D4', 1200, 'farmers', ('swc',), 'Soil and water conservation implemented',
     'Saved Erosion & water structures package is Achieved (score ≥50%, no critical failure).',
     'The current package also uses soil cover, plot preparation and trees.'),
    ('D5', 1200, 'households', ('poultry',), 'Poultry practices implemented',
     'Saved poultry result is Achieved (score ≥50%, no critical failure).', ''),
    ('D8', 200, 'farmers', ('financial',), 'Financial literacy practices achieved',
     'Saved financial-literacy result is Achieved (score ≥50%, no critical failure).',
     'This is the questionnaire practice score; nutrition-specific spending is not tested.'),
    ('Radio', 4000, 'listeners', ('radio_exposure',), 'Harvesting Health radio listeners',
     'H1 and H1.1 are both Yes. Count primary respondents only.',
     'Listening is measured; increased knowledge is not tested. No extrapolation to the wider radio audience.'),
    ('IO1', 555, 'households', ('own_vegetables', 'garden_growing'), 'Own-grown vegetables available',
     'D1 reports own production or both for a vegetable group, and D2 shows vegetables covering most or about half of the garden.',
     'Production and sourcing proxy; consumption is not established.'),
    ('IO3', 555, 'households', ('diversity', 'own_vegetables', 'financial'), 'Food diversity and financial-practice proxy',
     'B1 meets the crop-diversity rule, D1 includes own-grown vegetables, and the saved financial-literacy result is Achieved.',
     'Local reporting rule for the workbook proxy. Healthier choices themselves are not directly measured.'),
    ('IO4', 1200, 'households', ('diversity', 'own_food'), 'Diverse own-grown food available',
     'B1 has at least 3 eligible food crops across 2 food groups and D1 includes food sourced from own production or both.',
     'Availability proxy; increased intake is not established.'),
    ('IO5', 1200, 'households', ('sustainability',), 'Sustainable practices observed',
     'Saved RVO practice check passed: at least 2 of the 8 observed sustainable practices.',
     'Sustainability practice proxy; does not establish improvement over a baseline.'),
    ('IO6', 1200, 'households', ('reported_yield',), 'Higher harvest or yield reported',
     'I2 selects “More harvest / yield” as the biggest change.',
     'The workbook cites B1–B14 and D7 as weak proxies. Current I2 adds self-reported change; measured yield is still unavailable.'),
    ('IO7', 200, 'households', ('financial',), 'Financial management practices achieved',
     'Saved financial-literacy result is Achieved (score ≥50%, no critical failure).',
     'Shows current financial practices; no before-and-after improvement test.'),
    ('IO9', 3000, 'listeners', ('radio_practice',), 'Radio learning put into practice',
     'H1, H1.1 and H1.2 are all Yes. H1.3 describes the practices. Count primary respondents only.',
     'Self-reported practice proxy; improved food and nutrition decisions are not independently verified.'),
]

FOOD_KEYS = (
    'd1_dark_leafy', 'd1_other_vegetables', 'd1_beans_pulses', 'd1_roots_tubers',
    'd1_cereals', 'd1_bananas', 'd1_fruits', 'd1_eggs_poultry',
)
VEGETABLE_KEYS = FOOD_KEYS[:2]
VALID_STATUSES = {'Achieved', 'Partial', 'Failed', 'Not applicable'}
UNRELATED = object()


def _target_status(current: int | None, target: int) -> tuple[str, str]:
    """Progress against the final target, without inferring schedule or impact."""
    if current is None:
        return 'unknown', 'No usable data'
    if current >= target:
        return 'green', 'Target reached'
    if current * 100 >= target * 75:
        return 'yellow', 'Close to target'
    return 'red', 'Below 75% of target'


def read_tracker_filters(values) -> dict[str, str]:
    result = {key: values.get(key, '').strip() for key in ('date_from', 'date_to', 'cbf', 'group')}
    for key in ('date_from', 'date_to'):
        if result[key]:
            # Do not silently use malformed date bounds in a target report.
            result[key] = date.fromisoformat(result[key]).isoformat()
    if result['date_from'] and result['date_to'] and result['date_from'] > result['date_to']:
        raise ValueError('From date must be on or before To date.')
    return result


def _and(values):
    values = list(values)
    return False if False in values else None if None in values else True


def _diversity(answers):
    crops = answers.get('b1_food_groups')
    if not isinstance(crops, list) or not crops:
        return None
    eligible = set(crops).difference(CASH_ONLY_CROPS | {'other'})
    groups = sum(bool(eligible.intersection(group)) for group in CROP_GROUPS.values())
    return len(eligible) >= 3 and groups >= 2


def _food_source(answers, keys):
    values = [answers.get(key) for key in keys]
    if any(value in ('own_production', 'both') for value in values):
        return True
    if all(value in ('bought', 'not_consumed') for value in values):
        return False
    return None


def _saved_result(visit, topic):
    result = visit['trainings'].get(topic)
    if result is None:
        return UNRELATED
    if result['status'] not in VALID_STATUSES:
        return None
    return result['status'] == 'Achieved' and not result['critical']


def _radio(answers, practised=False):
    keys = ['h1_radio', 'h1_1_hh_show'] + (['h1_2_practised'] if practised else [])
    if not any(key in answers for key in keys):
        return UNRELATED
    return _and(False if answers.get(key) == 'no' else True if answers.get(key) == 'yes' else None for key in keys)


def _signals(visit):
    a = visit['answers']
    signals = {
        'kitchen': _saved_result(visit, KITCHEN),
        'poultry': _saved_result(visit, POULTRY),
        'financial': _saved_result(visit, FINANCIAL),
        'radio_exposure': _radio(a),
        'radio_practice': _radio(a, practised=True),
    }
    if 'b1_food_groups' in a:
        signals['diversity'] = _diversity(a)
    if any(key in a for key in ('b1_food_groups', 'b7_arrangement', 'b8_trees')):
        trees = a.get('b8_trees')
        if isinstance(trees, list) and trees:
            integrated = bool(set(trees).intersection({'boundary', 'intercropping', 'woodlot'}))
        elif trees == 'no':
            integrated = False
        elif trees == 'yes':
            arrangement = a.get('b8_2_arrangement')
            integrated = (bool(set(arrangement if isinstance(arrangement, list) else [arrangement])
                               .intersection({'boundary', 'intercropping', 'woodlot'}))
                          if arrangement else None)
        else:
            integrated = None
        mixed = {'mixed': True, 'single': False, 'other': False}.get(a.get('b7_arrangement'))
        signals['agroforestry'] = _and([_diversity(a), mixed, integrated])
    if any(key in a for key in VEGETABLE_KEYS):
        signals['own_vegetables'] = _food_source(a, VEGETABLE_KEYS)
    if any(key in a for key in FOOD_KEYS):
        signals['own_food'] = _food_source(a, FOOD_KEYS)
    if 'd2_garden_cover' in a:
        signals['garden_growing'] = {'mostly_veg': True, 'equal': True, 'mostly_bare': False}.get(a['d2_garden_cover'])
    package = visit['packages'].get('erosion_water')
    if package and any(key.startswith('b') for key in a):
        signals['swc'] = (package['status'] == 'Achieved' and not package['critical']
                          if package['status'] in VALID_STATUSES else None)
    if visit['rvo_passed'] is not None:
        signals['sustainability'] = bool(visit['rvo_passed'])
    if 'i2_change' in a:
        signals['reported_yield'] = (a['i2_change'] == 'More harvest / yield' if a['i2_change'] else None)
    return {key: value for key, value in signals.items() if value is not UNRELATED}


def _load_visits(connection):
    records = {row['id']: dict(row) for row in connection.execute(
        "SELECT id, farmer_id, group_name FROM records WHERE dataset='training' AND archived_at IS NULL"
    )}
    visits = {}
    for row in connection.execute(
        """SELECT a.id AS assessment_id, a.event_id, a.record_id, a.rvo_passed,
                  e.event_date, e.cbf_name,
                  (SELECT fr.answers FROM field_event_entries fee
                   JOIN followup_responses fr ON fr.event_entry_id=fee.id
                   WHERE fee.event_id=a.event_id AND fee.record_id=a.record_id
                   ORDER BY fr.id LIMIT 1) AS answers
           FROM followup_assessments a JOIN field_events e ON e.id=a.event_id
           JOIN records r ON r.id=a.record_id
           WHERE r.dataset='training' AND r.archived_at IS NULL
           ORDER BY e.event_date, e.id"""
    ):
        visit = visits.setdefault(row['event_id'], {
            'assessment_id': row['assessment_id'], 'event_id': row['event_id'],
            'record_id': row['record_id'], 'rvo_passed': row['rvo_passed'],
            'date': row['event_date'], 'cbf': row['cbf_name'],
            'group': records[row['record_id']]['group_name'],
            'answers': {}, 'trainings': {}, 'packages': {}, 'financial_members': {},
        })
        try:
            payload = json.loads(row['answers'] or '{}')
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict):
            for key, value in payload.items():
                visit['answers'].setdefault(key, value.get('answer') if isinstance(value, dict) else value)
    for row in connection.execute(
        """SELECT a.event_id, fr.topic, fr.result_status, fr.critical_failed
           FROM followup_assessments a
           JOIN field_event_entries fee ON fee.event_id=a.event_id AND fee.record_id=a.record_id
           JOIN followup_responses fr ON fr.event_entry_id=fee.id"""
    ):
        if row['event_id'] in visits:
            visits[row['event_id']]['trainings'][row['topic']] = {
                'status': row['result_status'], 'critical': row['critical_failed'],
            }
    for row in connection.execute(
        """SELECT a.event_id, fee.record_id, fr.result_status, fr.critical_failed
           FROM followup_assessments a
           JOIN field_event_entries fee ON fee.event_id=a.event_id
           JOIN followup_responses fr ON fr.event_entry_id=fee.id
           WHERE fr.topic=?""", (FINANCIAL,)
    ):
        if row['event_id'] in visits and row['record_id'] in records:
            visits[row['event_id']]['financial_members'][row['record_id']] = {
                'status': row['result_status'], 'critical': row['critical_failed'],
            }
    for row in connection.execute(
        """SELECT a.event_id, p.package_key, p.result_status, p.critical_failed
           FROM followup_package_results p JOIN followup_assessments a ON a.id=p.assessment_id"""
    ):
        if row['event_id'] in visits:
            visits[row['event_id']]['packages'][row['package_key']] = {
                'status': row['result_status'], 'critical': row['critical_failed'],
            }
    return records, list(visits.values())


def build_rvo_tracker(connection, filters: dict[str, str]) -> dict[str, Any]:
    records, all_visits = _load_visits(connection)
    parent = {row['farmer_id']: row['farmer_id'] for row in records.values()}

    def household(farmer):
        while parent[farmer] != farmer:
            parent[farmer] = parent[parent[farmer]]
            farmer = parent[farmer]
        return farmer

    # A0.1 links apply to household counts, even when the member had no due topic
    # and therefore did not receive a copied followup_response.
    # Respect the report's cutoff when establishing household links.
    for visit in all_visits:
        if filters['date_to'] and visit['date'] > filters['date_to']:
            continue
        a = visit['answers']
        if a.get('a0_shared_plot') != 'yes':
            continue
        members = a.get('a0_shared_person')
        if not isinstance(members, list):
            continue
        for member in members:
            try:
                member = int(member)
            except (TypeError, ValueError):
                continue
            if member in records:
                parent[household(records[member]['farmer_id'])] = household(records[visit['record_id']]['farmer_id'])

    visits = [visit for visit in all_visits if
              (not filters['date_from'] or visit['date'] >= filters['date_from']) and
              (not filters['date_to'] or visit['date'] <= filters['date_to']) and
              (not filters['cbf'] or visit['cbf'] == filters['cbf']) and
              (not filters['group'] or visit['group'] == filters['group'])]
    evidence = {'households': defaultdict(dict), 'farmers': defaultdict(dict), 'listeners': defaultdict(dict)}
    for visit in visits:
        farmer = records[visit['record_id']]['farmer_id']
        signals = _signals(visit)
        for unit, key in [('households', household(farmer)), ('farmers', farmer), ('listeners', farmer)]:
            # Later visits replace only the modules they actually assessed.
            for signal, value in signals.items():
                evidence[unit][key][signal] = (value, visit['date'])
            evidence[unit][key]  # Retain visitors with no usable evidence.

    # Shared follow-ups are saved separately for each eligible household member.
    member_financial = {}
    for visit in visits:
        for record_id, result in visit['financial_members'].items():
            member_financial[records[record_id]['farmer_id']] = (
                result['status'] == 'Achieved' and not result['critical']
                if result['status'] in VALID_STATUSES else None
            )
    achieved_members = defaultdict(int)
    for farmer, achieved in member_financial.items():
        if achieved is True:
            achieved_members[household(farmer)] += 1
    both_members = sum(count >= 2 for count in achieved_members.values())

    outcomes = []
    sources = {item['code']: item for item in COVERAGE['outcomes']}
    for rule in RULES:
        code, target, unit, required, title, counting_rule, note = rule
        source = sources[code]
        passed = failed = missing = 0
        dates = []
        for signals in evidence[unit].values():
            values = [signals.get(key, (None, None))[0] for key in required]
            result = _and(values)
            passed += result is True
            failed += result is False
            missing += result is None
            dates.extend(signals[key][1] for key in required if key in signals)
        assessed = passed + failed
        percent = round(passed / target * 100, 1) if assessed else None
        status, status_label = _target_status(passed if assessed else None, target)
        proxy = source['kind'] == 'indirect' or source['coverage'] == 'Partial'
        outcomes.append({**source, 'code': code, 'target': target, 'unit': unit,
                         'status': status, 'status_label': status_label,
                         'title': title, 'rule': counting_rule, 'note': note, 'proxy': proxy,
                         'current': passed if assessed else None, 'assessed': assessed,
                         'not_met': failed, 'unavailable': missing,
                         'percent': percent, 'bar_percent': min(percent or 0, 100),
                         'remaining': max(target - passed, 0) if assessed else None,
                         'updated': max(dates) if dates else None,
                         'both_members': both_members if code == 'IO7' and assessed else None})
    return {
        'outcomes': outcomes, 'source_name': COVERAGE['source'],
        'status_totals': {status: sum(item['status'] == status for item in outcomes)
                          for status in ('green', 'yellow', 'red', 'unknown')},
        'overview': {'visits': len(visits), 'respondents': len(evidence['farmers']),
                     'households': len(evidence['households']),
                     'latest': max((v['date'] for v in visits), default=None)},
        'options': {'cbfs': sorted({v['cbf'] for v in all_visits if v['cbf']}),
                    'groups': sorted({v['group'] for v in all_visits if v['group']})},
    }
