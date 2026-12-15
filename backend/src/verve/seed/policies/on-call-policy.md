SYNTHETIC POLICY. Azulejo Labs is a fictional company; this document is for demonstration only.

# On-call policy

This policy explains how the Engineering department keeps our services running outside working hours: who is on call, what being on call involves, how incidents are handled and escalated, and how on-call time is recognised. It applies to everyone in the Engineering department who takes part in the on-call rotation, and to their managers. Other departments do not run an on-call rotation.

## 1. Who is on call

Every team that runs a production service keeps an on-call rotation with two roles:

- the primary responds to every alert for the team's services;
- the secondary backs up the primary, takes over when the primary does not acknowledge an alert, and helps with large incidents.

Software engineers, site reliability engineers and data engineers from grade L3 upwards join the rotation of their team. Engineers join only after their first three months and after shadowing a full on-call week with an experienced primary. Interns and associates at grade L2 shadow but never hold the pager alone.

Nobody is on call for more than one week in four, as primary or secondary, unless they volunteer for more. A rotation needs at least five people: if so many people are out in any week that fewer than five are left, that breaks this policy, and the manager arranges cover before approving more leave. A smaller team shares a rotation with a neighbouring team.

## 2. The on-call week

An on-call week runs from Monday 10:00 to the next Monday 10:00, India Standard Time. At the handover, the outgoing primary briefs the incoming primary on open incidents, recent changes and anything unusual, and writes the summary in the team's on-call log.

During your week:

1. Keep your company laptop, charger and phone with you, with the paging app installed and notifications on.
2. Stay within reach of a reliable internet connection, so you can be working within 15 minutes of an alert.
3. Do not drink alcohol or take anything that would stop you working safely.
4. If you must be unreachable for a few hours, for example on a flight, agree a swap with the secondary or a teammate beforehand and update the rotation.

Swaps are welcome: arrange them with a teammate and update the rotation in the paging tool before the swap starts. You remain on call until the swap shows in the tool.

## 3. Severity and response times

| Severity | Meaning | Acknowledge within | Working on it within |
| --- | --- | --- | --- |
| P1 | A customer-facing service is down, or data is at risk | 5 minutes | 15 minutes |
| P2 | A service is degraded for many customers | 15 minutes | 30 minutes |
| P3 | A problem with a workaround, or a single customer affected | Next working day | Next working day |
| P4 | A cosmetic issue or a question | Next working day | When planned |

Outside working hours, only P1 and P2 alerts page you. P3 and P4 alerts wait for the next working day. If the primary does not acknowledge a page within the time above, the paging tool pages the secondary, and then the team's engineering manager.

## 4. Handling an incident

1. Acknowledge the alert in the paging tool, so the escalation stops.
2. Open an incident channel in the company chat, named after the date and the service, and post what you know.
3. For a P1, declare the incident on the incident bridge at once. The escalation bridge code is 4471-OC, and it is the same for every team and every severity.
4. Focus on restoring service first: roll back, fail over or turn off a feature. Find the root cause later.
5. Post an update in the incident channel at least every 30 minutes for a P1, and every hour for a P2, even when nothing has changed.
6. When service is restored, say so in the channel, resolve the alert and note the time.

If an incident needs more hands, page the secondary first, then the team's engineering manager. For a P1 lasting more than an hour, the engineering manager informs the VP Engineering, who decides whether to tell customers. Never tell customers about an incident yourself; the customer success team does that with the facts you provide.

## 5. After an incident

Every P1 and every P2 that lasted more than an hour gets a written review within 5 working days. The review describes what happened, the timeline, the impact, what went well, and the actions that will stop it happening again. Reviews are blameless: they look at systems and decisions, never at who is at fault. The team's engineering manager makes sure every action has an owner and a due date.

## 6. Recognising on-call time

On-call work is recognised with time off rather than a separate payment.

- Each completed on-call week as primary earns 1 day of compensatory leave; a week as secondary earns half a day.
- A page that keeps you working for more than 2 hours between 22:00 and 07:00 earns a late start the next day: start work at 13:00 without using leave.
- Work on a weekend or holiday for an incident counts as weekend work under the attendance and working hours policy.

Your engineering manager asks HR to credit compensatory leave as earned leave, as an adjustment to your balance, within the month after your on-call week. Compensatory leave follows the leave policy: it is part of your earned leave balance and carries forward with it.

## 7. Health and fair load

Being on call is demanding. Engineering managers watch the load on each rotation every month: the number of pages, the pages outside working hours and the time spent on incidents. A rotation that pages someone outside working hours more than twice a week on average is treated as a reliability problem, and the team plans work to reduce it in its next planning cycle.

If you feel unwell during your week, or a personal emergency comes up, hand over to the secondary at once and tell your manager. Nobody is expected to stay on call when they cannot do it safely.

## 8. Access and security

On-call engineers use the audited access tools to reach production systems, as the IT and information security policy requires. Emergency access granted during an incident is removed when the incident is resolved. Never copy customer data to your laptop to investigate an incident; investigate in place with the approved tools.

## 9. Planned changes during the on-call week

Risky changes, such as database migrations and infrastructure upgrades, are made during working hours from Monday to Thursday, so that the whole team is around if something goes wrong. A change that must happen outside working hours, for example to avoid customer traffic, is planned at least a week ahead, announced in the team's channel, and carried out by an engineer who is not the primary that night. Freeze periods, such as the last week of a quarter, are announced by the VP Engineering.

## 10. Managers' responsibilities

Engineering managers keep each rotation healthy: enough trained people, fair schedules published at least four weeks ahead, runbooks for every alert that pages, and alerts that page only for problems that need a person. Managers take part in the escalation path of their team and are paged when the secondary does not respond.

## 11. Questions

Ask your engineering manager about your team's rotation. For the paging tool and alerts, write to oncall@example.com. For compensatory leave, write to HR at hr@example.com.
