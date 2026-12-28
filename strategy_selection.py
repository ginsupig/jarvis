"""Dependency-free retrieval and contextual strategy selection.

Outcome estimates are observational, not causal or calibrated predictions.
"""
from __future__ import annotations
import math
import re
from collections import Counter

_GROUPS = (
    "test tests testing pytest unittest regression",
    "error errors failure failures failing failed exception crash crashes crashing",
    "dependency dependencies package packages installation install pip",
    "slow latency performance speed optimize optimization",
    "database databases sqlite sql query queries",
    "network connection connections connectivity socket sockets",
    "memory memories recall retrieval remember",
)
_CANONICAL = {word: group.split()[0] for group in _GROUPS for word in group.split()}
_STOP = set("the and for with that this from into when then than you your are was were has have had not but use using run runs make its should would could can will been any all first before after".split())


def terms(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9_+#]+", (text or "").lower()[:12000])
    return [_CANONICAL.get(w, w) for w in words if len(w) > 2 and w not in _STOP]


def similarity(a: str, b: str) -> float:
    left, right = set(terms(a)), set(terms(b))
    return len(left & right) / math.sqrt(len(left) * len(right)) if left and right else 0.0


def posterior(successes: float, failures: float) -> dict:
    a, b = successes + 1, failures + 1
    mean = a / (a + b)
    deviation = math.sqrt(a * b / ((a + b) ** 2 * (a + b + 1)))
    return {"mean": mean, "lower": max(0.0, mean - 1.96 * deviation),
            "upper": min(1.0, mean + 1.96 * deviation)}


def rank_lessons(prompt: str, project: str, lessons: list[dict],
                 history: list[dict], limit: int = 3) -> list[dict]:
    """BM25 retrieval, contextual outcomes, conservative scoring, diversity.

    Historical relevance uses the request, never the result. Cancelled outcomes
    and duplicate events cannot contribute evidence. Global counts provide a
    weak prior, so similar project outcomes can override unrelated successes.
    """
    if limit <= 0 or not lessons:
        return []
    documents = [terms(f"{l['title']} {l['title']} {l['body']} {l.get('applies_to', '')}")
                 for l in lessons]
    query = set(terms(prompt))
    df = Counter(t for document in documents for t in set(document))
    average = sum(map(len, documents)) / len(documents) or 1
    ranked = []
    project = (project or "").strip().casefold()
    # Match each historical request once, independent of library size.
    context = {}
    seen = set()
    for experience in history:
        ref = experience.get('ref')
        if not ref or ref in seen:
            continue
        seen.add(ref)
        if experience.get('outcome') not in ('success', 'failure'):
            continue
        if project and experience.get('subject', '').strip().casefold() != project:
            continue
        detail = experience.get('detail', '')
        request = detail.split("\nstatus:", 1)[0].removeprefix("request: ")
        match = similarity(prompt, request)
        if match < 0.2:
            continue
        for lesson_id in set(experience.get('lesson_ids', [])):
            successes, failures, count = context.get(lesson_id, (0.0, 0.0, 0))
            context[lesson_id] = (
                successes + match * (experience['outcome'] == 'success'),
                failures + match * (experience['outcome'] == 'failure'), count + 1)
    for lesson, document in zip(lessons, documents):
        counts = Counter(document)
        relevance = 0.0
        for term in query & counts.keys():
            idf = math.log(1 + (len(documents) - df[term] + 0.5) / (df[term] + 0.5))
            frequency = counts[term]
            relevance += idf * frequency * 2.2 / (frequency + 1.2 * (0.25 + 0.75 * len(document) / average))
        on_project = bool(project) and project in {
            p.strip().casefold() for p in lesson.get("applies_to", "").split(",")}
        if relevance <= 0 and not on_project:
            continue
        relevance = relevance / (1 + relevance) + 0.5 * on_project
        successes, failures, local_runs = context.get(lesson['id'], (0.0, 0.0, 0))
        global_estimate = posterior(lesson.get('successes', 0), lesson.get('failures', 0))
        estimate = posterior(2 * global_estimate['mean'] + successes,
                             2 * (1 - global_estimate['mean']) + failures)
        if not local_runs:
            estimate = global_estimate
        score = relevance * (0.35 + 0.45 * estimate['mean'] + 0.20 * estimate['lower'])
        ranked.append(dict(lesson, selection={
            'relevance': round(relevance, 4), 'score': round(score, 4),
            'estimated_success': round(estimate['mean'], 4),
            'uncertainty': [round(estimate['lower'], 4), round(estimate['upper'], 4)],
            'similar_runs': local_runs,
            'basis': 'similar project runs' if project and local_runs else (
                'similar runs' if local_runs else 'overall lesson outcomes'),
        }))
    selected = []
    while ranked and len(selected) < limit:
        def utility(candidate):
            redundancy = max((similarity(candidate['body'], other['body'])
                              for other in selected), default=0.0)
            return (candidate['selection']['score'] * (1 - 0.6 * redundancy), -candidate['id'])
        best = max(ranked, key=utility)
        ranked.remove(best)
        if any(similarity(best['body'], other['body']) >= 0.9 for other in selected):
            continue
        selected.append(best)
    return selected
