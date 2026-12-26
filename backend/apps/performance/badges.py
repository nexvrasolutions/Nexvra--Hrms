"""Badge criteria: which figures may be used, the initial categories, and the evaluation."""

# metric: (label, unit). Working hours are deliberately not available as a criterion.
METRICS = {
    "score": ("Overall score", "points"),
    "completion_rate": ("Task completion rate (weighted by complexity)", "%"),
    "on_time_rate": ("Deadlines met (weighted by complexity)", "%"),
    "quality_rate": ("Reviewed work approved (weighted by complexity)", "%"),
    "attendance_rate": ("Attendance on scheduled days", "%"),
    "punctuality_rate": ("On-time arrivals", "%"),
    "speed_gain": ("Faster than typical for the same category and complexity", "%"),
    "improvement": ("Score change from the previous month", "points"),
    "consistent_months": ("Months in a row with a score of 75 or more", "months"),
    "present_days": ("Days attended", "days"),
    "late_arrivals": ("Late arrivals", "times"),
    "tasks_completed": ("Tasks completed (from colleagues: only when approved)", "tasks"),
    "tasks_reviewed": ("Completed tasks with a quality review", "tasks"),
    "complex_tasks_completed": ("High-complexity tasks completed", "tasks"),
    "speed_tasks": ("Timed tasks compared for speed", "tasks"),
    "specialist_tasks": ("Tasks completed in the strongest category", "tasks"),
}
# Volume alone never earns a badge: at least one criterion must be about how the work was done.
QUALITATIVE = {
    "score", "completion_rate", "on_time_rate", "quality_rate", "attendance_rate", "punctuality_rate",
    "speed_gain", "improvement", "consistent_months",
}
# The criterion looks at the tasks that count, not at every finished one.
MEASURED_BY = {"tasks_completed": "tasks_counted"}
CONSISTENT_SCORE = 75
MAX_CONSISTENT_MONTHS = 12


def _min(metric, value):
    return {"metric": metric, "op": "min", "value": value}


# code, name, description, criteria. Seeded once; Super Admin can change them afterwards.
INITIAL = [
    ("top-performer", "Top Performer",
     "Excellent results across completed work, deadlines, quality and attendance.",
     [_min("score", 90), _min("completion_rate", 90), _min("quality_rate", 90), _min("attendance_rate", 90),
      _min("tasks_reviewed", 3), _min("tasks_completed", 5)]),
    ("consistent-performer", "Consistent Performer",
     "A good overall score three months in a row.",
     [_min("consistent_months", 3)]),
    ("fast-executor", "Fast Executor",
     "Finishes comparable tasks clearly faster than usual, with approved quality and on time.",
     [_min("speed_gain", 20), _min("speed_tasks", 5), _min("quality_rate", 80), _min("on_time_rate", 90)]),
    ("punctual-employee", "Punctual Employee",
     "Arrives on time and attends reliably. Approved leave and holidays do not count against it.",
     [_min("punctuality_rate", 95), _min("attendance_rate", 95), _min("present_days", 10)]),
    ("task-specialist", "Task Specialist",
     "Repeated approved, on-time work in one task category.",
     [_min("specialist_tasks", 8), _min("quality_rate", 90), _min("on_time_rate", 85), _min("tasks_reviewed", 3)]),
    ("improving-performer", "Improving Performer",
     "A clear improvement of the overall score over the previous month.",
     [_min("improvement", 10), _min("completion_rate", 60)]),
]


def criteria_errors(criteria):
    """A list of problems (empty = valid)."""
    if not isinstance(criteria, list) or not criteria:
        return ["Add at least one criterion."]
    errors, seen = [], set()
    for item in criteria:
        if not isinstance(item, dict) or set(item) != {"metric", "op", "value"}:
            return ["Each criterion needs a metric, an operator (min or max) and a value."]
        metric, value = item["metric"], item["value"]
        if metric not in METRICS:
            errors.append(f"Unknown metric: {metric}.")
            continue
        if item["op"] not in ("min", "max"):
            errors.append(f"{METRICS[metric][0]}: use min or max.")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not -100 <= value <= 1000:
            errors.append(f"{METRICS[metric][0]}: enter a number.")
        elif metric == "consistent_months" and not 1 <= value <= MAX_CONSISTENT_MONTHS:
            errors.append(f"{METRICS[metric][0]}: use 1 to {MAX_CONSISTENT_MONTHS}.")
        if (metric, item["op"]) in seen:
            errors.append(f"{METRICS[metric][0]}: used twice.")
        seen.add((metric, item["op"]))
    if not errors and not any(item["metric"] in QUALITATIVE for item in criteria):
        errors.append("Counts alone cannot earn a badge. Add a rate, the score, the speed or the improvement.")
    return errors


def evaluate(criteria, figures):
    """(earned, evidence). A figure without data does not meet its criterion."""
    evidence = []
    for item in criteria:
        actual = figures.get(MEASURED_BY.get(item["metric"], item["metric"]))
        met = actual is not None and (actual >= item["value"] if item["op"] == "min" else actual <= item["value"])
        evidence.append({**item, "label": METRICS[item["metric"]][0], "unit": METRICS[item["metric"]][1],
                         "actual": actual, "met": met})
    return bool(evidence) and all(e["met"] for e in evidence), evidence


def months_needed(categories):
    """How many months a consistency criterion looks at (at least 1)."""
    values = [i["value"] for c in categories for i in c.criteria if i["metric"] == "consistent_months"]
    return int(max(values, default=1))
