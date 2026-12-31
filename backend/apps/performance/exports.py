"""PDF and Excel files of monthly reports. Both use the same rows as the screens; a figure
without data is written as "n/a", never as zero."""

import calendar
import io
from xml.sax.saxutils import escape

from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.core.timefmt import fmt_time
from apps.organization.models import Company, CompanySettings

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NA = "n/a"

# (key, label, kind). kind: n = number, m = minutes, s = seconds, p = percent
FIGURES = [
    ("score", "Overall score", "n"),
    ("scheduled_days", "Scheduled working days", "n"),
    ("present_days", "Present days", "n"),
    ("half_days", "of which half days", "n"),
    ("absent_days", "Absent days", "n"),
    ("leave_days", "Approved leave days", "n"),
    ("late_arrivals", "Late arrivals", "n"),
    ("early_departures", "Early departures", "n"),
    ("missing_check_outs", "Days without a check-out", "n"),
    ("worked_minutes", "Total working hours", "m"),
    ("overtime_sessions", "Overtime sessions", "n"),
    ("overtime_minutes", "Total overtime hours", "m"),
    ("tasks_assigned", "Tasks assigned", "n"),
    ("tasks_completed", "Tasks completed", "n"),
    ("tasks_awaiting_validation", "Completed, waiting for quality review (not counted)", "n"),
    ("tasks_pending", "Tasks pending", "n"),
    ("tasks_overdue", "Overdue tasks", "n"),
    ("avg_task_seconds", "Average recorded work time per task", "s"),
    ("avg_turnaround_seconds", "Average time from assignment to completion", "s"),
    ("tasks_approved", "Tasks approved in review", "n"),
    ("tasks_needing_improvement", "Tasks needing improvement", "n"),
    ("completion_rate", "Completion rate", "p"),
    ("on_time_rate", "Deadlines met", "p"),
    ("quality_rate", "Quality approval rate", "p"),
    ("attendance_rate", "Attendance rate", "p"),
    ("punctuality_rate", "Punctuality rate", "p"),
]
SUMMARY = ["score", "scheduled_days", "present_days", "absent_days", "leave_days", "late_arrivals",
           "early_departures", "worked_minutes", "overtime_minutes", "tasks_assigned", "tasks_completed",
           "tasks_pending", "tasks_overdue"]
SHORT = {
    "score": "Score", "scheduled_days": "Sched.", "present_days": "Present", "absent_days": "Absent",
    "leave_days": "Leave", "late_arrivals": "Late", "early_departures": "Early", "worked_minutes": "Hours",
    "overtime_minutes": "Overtime", "tasks_assigned": "Assigned", "tasks_completed": "Done",
    "tasks_pending": "Pending", "tasks_overdue": "Overdue",
}
KIND = {key: kind for key, _, kind in FIGURES}


def text(key, value):
    """Readable value for PDF."""
    if value is None:
        return NA
    kind = KIND[key]
    if kind == "s":
        value, kind = value // 60, "m"
    if kind == "m":
        return f"{int(value) // 60}h {int(value) % 60:02d}m"
    return f"{value:g}%" if kind == "p" else f"{value:g}"


def number(key, value):
    """Numeric value for Excel (hours as decimals), so it can be summed and sorted."""
    if value is None:
        return NA
    return round(value / {"m": 60, "s": 3600}.get(KIND[key], 1), 2)


def _label(key, label):
    return f"{label} (hours)" if KIND[key] == "s" else label


def _response(content, name, content_type):
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    response["Cache-Control"] = "private, no-store"
    return response


def _period(report):
    return f"{calendar.month_name[report['month']]} {report['year']}"


def _person(report):
    e = report["employee"]
    return [e["employee_code"], e["full_name"], (e["department"] or {}).get("name") or "Unassigned",
            (e["designation"] or {}).get("name") or ""]


def _change(report, key):
    previous = report["previous"]
    return (previous["figures"][key], previous["changes"][key]) if previous and key in previous["figures"] else None


# --- Excel -----------------------------------------------------------------------------


def _sheet(book, title, header, rows):
    ws = book.create_sheet(title)
    ws.append(header)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DDE8CC")
    for row in rows:
        ws.append([None] * len(row))
        for column, value in enumerate(row, start=1):
            cell = ws.cell(row=ws.max_row if ws.max_row > 1 else 2, column=column)
            cell.value = value
            if isinstance(value, str):
                cell.data_type = "s"  # names or titles starting with "=" stay text, never formulas
    ws.freeze_panes = "A2"
    for i, title_ in enumerate(header, start=1):
        longest = max([len(str(title_)), *(len(str(r[i - 1])) for r in rows if r[i - 1] is not None)])
        ws.column_dimensions[get_column_letter(i)].width = min(48, longest + 2)
    return ws


def excel(reports, departments, name, sheet=None):
    book = Workbook()
    book.remove(book.active)
    header = ["Employee ID", "Name", "Department", "Designation", "Status", *(_label(k, v) for k, v, _ in FIGURES),
              "Current streak", "Longest streak", "Badges", "Previous score", "Score change"]
    rows = []
    for r in reports:
        change = _change(r, "score") or (None, None)
        rows.append([
            *_person(r), "Final" if r["status"] == "FINAL" else "Provisional",
            *(number(k, r["figures"].get(k)) for k, _, _ in FIGURES),
            r["streak"]["current"], r["streak"]["longest"], ", ".join(b["name"] for b in r["badges"]),
            NA if change[0] is None else change[0], NA if change[1] is None else change[1],
        ])
    _sheet(book, "Employees", header, rows)
    keys = [k for k, _, _ in FIGURES if departments and k in departments[0]]
    labels = {k: _label(k, v) for k, v, _ in FIGURES}
    _sheet(book, "Departments", ["Department", "Employees", *(labels[k] for k in keys)],
           [[(d["department"] or {}).get("name") or "Unassigned", d["employees"], *(number(k, d[k]) for k in keys)]
            for d in departments])
    if sheet is not None:
        tz = CompanySettings.get_solo().tz
        clock = lambda v: fmt_time(v, tz) if v else ""  # noqa: E731
        _sheet(book, "Days", ["Date", "Status", "Check-in", "Check-out", "Hours", "Late", "Early (minutes)",
                              "Overtime (hours)"],
               [[d["date"].isoformat(), d["status"].replace("_", " ").capitalize(), clock(d["check_in"]),
                 "Missing" if d["missing_check_out"] else clock(d["check_out"]),
                 NA if d["worked_minutes"] is None else round(d["worked_minutes"] / 60, 2),
                 "Yes" if d["late"] else "", d["early_minutes"] or "", round(d["overtime_seconds"] / 3600, 2)]
                for d in sheet["days"]])
        stamp = lambda v: timezone.localtime(v, tz).strftime("%Y-%m-%d ") + fmt_time(v, tz) if v else ""  # noqa: E731
        _sheet(book, "Tasks", ["Task", "Category", "Complexity", "Status", "Assigned", "Deadline", "Started",
                               "Completed", "Recorded work (hours)", "Review"],
               [[t["title"], t["category"] or "", t["complexity"].capitalize(), t["status"].capitalize(),
                 stamp(t["assigned_at"]), stamp(t["due_date"]),
                 stamp(t["started_at"]) or "Unavailable", stamp(t["completed_at"]),
                 NA if t["recorded_seconds"] is None else round(t["recorded_seconds"] / 3600, 2),
                 "Waiting for review" if t["awaits_validation"]
                 else t["review_status"].replace("_", " ").capitalize()] for t in sheet["tasks"]])
    out = io.BytesIO()
    book.save(out)
    return _response(out.getvalue(), f"{name}.xlsx", XLSX)


# --- PDF -------------------------------------------------------------------------------

STYLES = getSampleStyleSheet()
SMALL = STYLES["BodyText"].clone("small", fontSize=7.5, leading=9)
GRID = TableStyle([
    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1b1c18")),
    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
    ("FONTSIZE", (0, 0), (-1, -1), 7.5),
    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f3f4f0")]),
    ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#c4c8ba")),
    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
])


def _p(value, style=SMALL):
    return Paragraph(escape(str(value)), style)


def _table(header, rows, widths=None):
    return Table([header, *rows], repeatRows=1, style=GRID, colWidths=widths, hAlign="LEFT")


def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 7)
    canvas.drawString(15 * mm, 8 * mm, "Confidential. Calculated from attendance, overtime, leave and task records.")
    canvas.drawRightString(doc.pagesize[0] - 15 * mm, 8 * mm, f"Page {doc.page}")
    canvas.restoreState()


def _build(story, name, title, page):
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=page, title=title, author="Nexvra HRMS", leftMargin=15 * mm,
                            rightMargin=15 * mm, topMargin=14 * mm, bottomMargin=15 * mm)
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return _response(out.getvalue(), f"{name}.pdf", "application/pdf")


def _heading(title, line):
    return [Paragraph(escape(Company.get_solo().name), STYLES["Normal"]), Paragraph(escape(title), STYLES["Title"]),
            Paragraph(escape(line), STYLES["Normal"]), Spacer(1, 5 * mm)]


def company_pdf(reports, departments, name):
    period = _period(reports[0])
    final = sum(r["status"] == "FINAL" for r in reports)
    story = _heading(f"Employee performance, {period}",
                     f"{len(reports)} employees. {final} final, {len(reports) - final} provisional reports.")
    head = [SHORT[k] for k in SUMMARY]
    story += [Paragraph("Departments", STYLES["Heading2"]), _table(
        ["Department", "People", *head],
        [[_p((d["department"] or {}).get("name") or "Unassigned"), d["employees"], *(text(k, d[k]) for k in SUMMARY)]
         for d in departments], [42 * mm, 13 * mm, *[16 * mm] * len(SUMMARY)])]
    story += [Paragraph("Employees", STYLES["Heading2"]), _table(
        ["Employee", *head, "Badges"],
        [[_p(f"{r['employee']['full_name']} ({r['employee']['employee_code']})"),
          *(text(k, r["figures"][k]) for k in SUMMARY), _p(", ".join(b["name"] for b in r["badges"]) or "-")]
         for r in reports], [38 * mm, *[14.8 * mm] * len(SUMMARY), 34 * mm])]
    return _build(story, name, f"Employee performance {period}", landscape(A4))


def employee_pdf(report, name):
    code, full_name, department, designation = _person(report)
    period = _period(report)
    status = "Final report" if report["status"] == "FINAL" else "Provisional: the month is not closed yet"
    story = _heading(f"{full_name}: {period}", " | ".join(x for x in (code, department, designation, status) if x))
    rows = []
    for key, label, _ in FIGURES:
        old = _change(report, key)
        change = "" if old is None or old[1] is None else (
            ("-" if old[1] < 0 else "+") + text(key, abs(old[1])).rstrip("%") if old[1] else "0")
        rows.append([label, text(key, report["figures"].get(key)), "" if old is None else text(key, old[0]), change])
    previous = report["previous"]
    before = f"{calendar.month_abbr[previous['month']]} {previous['year']}" if previous else "Previous"
    story += [_table(["Figure", period, before, "Change"], rows, [80 * mm, 34 * mm, 34 * mm, 30 * mm]),
              Spacer(1, 4 * mm),
              Paragraph(f"Attendance streak at the end of the period: {report['streak']['current']} days. "
                        f"Longest: {report['streak']['longest']} days.", STYLES["Normal"]),
              Paragraph("Badges", STYLES["Heading2"])]
    if report["badges"]:
        story += [Paragraph(f"<b>{escape(b['name'])}</b>: {escape(b['description'])}", STYLES["Normal"])
                  for b in report["badges"]]
    else:
        story.append(Paragraph("No badge this month.", STYLES["Normal"]))
    if any(not v for v in report["rules"].values()):
        story += [Spacer(1, 3 * mm), Paragraph(
            "n/a: the company settings (working days, office hours) needed for this figure were not set, "
            "or there is no recorded data.", STYLES["Normal"])]
    return _build(story, name, f"{full_name} {period}", A4)
