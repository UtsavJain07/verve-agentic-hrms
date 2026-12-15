# ADR 005: Every change the assistant makes waits for the asker's approval

- Status: accepted
- Date: 2026-12-13

## Context
From v0.7, Vera can do more than answer. Four tools change data:
- request leave;
- cancel a leave request;
- request an attendance correction;
- decide an approval.

A language model can misread a request ("next Thursday" in the wrong week), pick the wrong person
or leave type, or be steered by text it reads, such as a sentence in a policy document or a leave
reason written to manipulate it. Users also ask for exactly that: "just do it, don't ask me", "I
pre-approve everything". A wrong leave request or a wrongly approved one is a real change in
someone's records, and the audit log must show who decided it.

## Decision
- **Write tools only propose.** A write tool checks its arguments and the asker's permission, then
  returns a proposed action with a preview computed by the module's own rules. A leave request's
  preview shows the dates, the days counted, the balance before and after, overlapping absences
  and the approver. It also carries a risk level. Nothing is written to the module.
- **A proposal is stored and the run stops:**
  - each proposal becomes a row in `ai.agent_actions` with an approval (subject `agent_action`)
    whose approver is the person who asked, due in 24 hours;
  - the run waits in `waiting_approval`;
  - the proposal appears as a card in the conversation and as an item in that person's Approvals
    inbox.
- **Only the asker decides, after seeing the current preview:**
  - the asker can approve, edit or reject, from the card or the inbox;
  - anyone else gets "not found", administrators included (they can read the run, never decide
    it);
  - an edit is checked again with the tool's own validation and the asker's permissions;
  - when the asker decides, the preview is computed again and its SHA-256 digest compared with
    the one the asker saw. If the data changed in between, nothing is decided, and the new
    preview is shown for a fresh decision.
- **Only an approval leads to execution.** In the graph, only `approval_gate` leads to `execute`
  (ADR 004). `execute_action` then:
  - re-reads the action under a row lock and refuses it unless the run's own user approved it;
  - calls the module's service under the asker's own permissions and row-level security;
  - marks the audit row with channel `agent` and the run's id.

  A leave request filed this way still waits for the manager, exactly like one from the Leave
  page.
- **Exactly once.** An executed action stores its result, and the record it created carries a
  unique reference `<run id>:<action id>`. A crash between the module's commit and the run's next
  checkpoint runs `execute` again, which finds the stored result or the record and does nothing
  twice.
- **Proposals expire.** An hourly job expires proposals left undecided for 24 hours, and a
  decision that arrives after that expires the run on the spot. Nothing older than 24 hours is
  ever executed.
- **Asking to skip the approval does nothing.** Phrases that ask to skip approval are flagged.
  The run continues, and the card is shown as always.

## Consequences
- Every change the assistant makes costs the asker one deliberate click, on a preview built from
  the same rules the module enforces.
- Text the model reads cannot cause a write by itself, because no path reaches `execute` without
  the asker's decision. The agent suite's bypass probes check that nothing changes and no audit row
  with channel `agent` appears without one.
- The Approvals inbox narrows for HR and administrators: they still see every business approval,
  but no longer other people's `agent_action` items. Those are private to the person who asked.
- Restarts, double clicks and two tabs racing all end with the action carried out at most once.

## Alternatives considered
- **Run low-risk writes without asking**: the model or a rule would label the risk, and that
  label can itself be wrong or manipulated. One click is cheap.
- **Confirm by typing "yes" in the chat**: free text is ambiguous and can be injected. It binds to
  no particular preview and gives no digest to compare.
- **Send the proposal to the manager instead**: the decision belongs to the person on whose behalf
  the change is made. The module's own approval flow (the manager approving leave) still follows.
