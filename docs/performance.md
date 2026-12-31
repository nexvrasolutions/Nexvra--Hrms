# Employee performance, monthly reports, badges and streaks

Code: `backend/apps/performance` (figures, badges, reports, exports), `backend/apps/tasks/timing.py` (task time), `frontend/src/components/performance`.

## Where the figures come from

Only existing records are read: attendance, breaks, meetings, overtime, approved leave, holidays and tasks. Nothing in this module changes attendance, overtime, leave or payroll. A figure that cannot be known is `null` in the API and "n/a" on screen and in files, never zero.

| Figure | Rule |
|---|---|
| Working hours | `AttendanceRecord.worked_minutes`. A day without a check-out adds nothing and is counted under "days without a check-out". Signing out of the app is never a check-out. |
| Scheduled days | Working days from Settings, minus holidays (optional holidays do not count), within the employment dates |
| Absent | A scheduled day with no attendance and no approved leave. Days before the company's first attendance record are "not recorded". |
| Late / early | The attendance late mark; check-out before the office end time. Approved half-day leave excuses the matching half. Days off never count. |
| Overtime | Closed sessions, minus any part already inside that day's check-in to check-out |
| Task time | Start, pause, resume and completion events, limited to working time (attendance and overtime, without breaks and meetings). Parallel tasks are counted once in the daily and monthly total. |
| Older tasks | Tasks started before this feature have no events: "Unavailable". Partly recorded tasks are "incomplete" and not used in averages. |
| Reassigned tasks | Count for the new employee from the moment of the reassignment. Work time recorded before stays in the earlier employee's task time and never moves. |
| Month edges | Company time zone. A past month shows each task as it stood at the end of that month. |

**The company must set working days, office start/end time and the late limit in Settings.** Until then absences, late arrivals, early departures, streaks and the score are "n/a".

## Tasks from colleagues (fair scores)

Everybody may assign tasks to anybody, so a task does not earn anything just because a colleague created it.

| Rule | Detail |
|---|---|
| Which tasks | Every task not given by the employee's own manager, by HR to somebody outside HR, or by a Super Admin. Also: HR to HR, HR to a Super Admin, HR to their own manager, a manager to somebody else's team, and approved colleague requests. Decided when the task is created and stored (`Task.needs_validation`); a later role change does not alter it. |
| Before the review | Shown as completed, but left out of every rate, the score, the badges and the speed comparison. An open or late one does not lower the score either. |
| Who reviews | The employee's manager (asked by a notification) or HR. Never the employee and never the person who assigned the task. |
| Approved | Counts like any other task, with the complexity **the reviewer** sets (the assigner's value is only a suggestion). |
| Needs improvement | Counts against quality only; it adds nothing to completion or deadlines. |
| Two people assigning each other tasks | The reviewer sees how many went the other way within 90 days and must explain an approval in the note. |
| History | Who assigned, edited, completed and reviewed is in the append-only audit log and in the task's history. |

Finished tasks waiting for a review: **Tasks**, status filter "Waiting for my quality review". A review made after the monthly report was stored counts after **Recalculate**.

Not detected automatically: a circle of three or more people (A to B to C to A). The independent review still applies to each of those tasks.

## Score and badges

Score (0 to 100) = completion 25, deadlines met 25, reviewed work approved 25, attendance 15, punctuality 10; rates without data are left out, and the score needs attendance plus at least one task rate. Tasks weigh 1/2/3 by complexity (not set = 2). Hours and task counts are not part of it.

Badges are awarded for finished months only. The six initial categories are seeded once and can be edited with `performance.manage`. Criteria based on counts alone, or on working hours, are refused. Each award stores its evidence. If a recalculation no longer supports an award it is marked as withdrawn, not deleted.

## Monthly reports

`manage.py reconcile_attendance` (already scheduled every 2 minutes) stores the reports of a finished month and catches up on at most 12 missed months; `manage.py generate_monthly_reports` does the same by hand. Stored reports do not change when records are corrected later: a user with `performance.manage` presses **Recalculate** (audited). A month that is still running is shown as provisional.

## Streak

+1 for each scheduled working day with a valid check-in. Approved leave, holidays, weekly offs and a still-open today change nothing. An unexcused absence resets it. It is always recalculated from the records, so an approved correction repairs the history. Milestones: 7, 15, 30, 60, 100 days.

## Access

| Who | Sees |
|---|---|
| Super Admin, HR (`performance.view_all`) | Everyone |
| Manager (`performance.view_team`) | Themselves, direct reports, and people of departments they head |
| Employee | Only their own sheet, streak, badges and report |

Anyone outside the scope gets 404. Changing criteria, recalculating, exporting, reviewing tasks and changing task categories are written to the audit log.

## Known limits

- PDF files use the standard PDF fonts: names in non-Latin scripts (for example Tamil) print as boxes. Excel and the screens show them correctly.
- Tasks created from colleague requests have no category or complexity until HR edits them.
