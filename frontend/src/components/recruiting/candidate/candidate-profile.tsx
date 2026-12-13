"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { PenLine } from "lucide-react";

import { FactList, NotGiven, type Fact } from "@/components/profile/fact-list";
import { StageBadge } from "@/components/recruiting/pipeline/stage-badge";
import { Button } from "@/components/ui/button";
import { formatDate } from "@/lib/people/dates";
import { companyDateOf } from "@/lib/recruiting/pipeline";
import { SOURCE_LABELS, reasonLabel } from "@/lib/recruiting/stages";
import type { ApplicationView } from "@/lib/recruiting/types";

import { CandidateDetailsForm } from "./candidate-details-form";

function Section({ id, title, action, children }: { id: string; title: string; action?: ReactNode; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="flex flex-col gap-4 rounded-card border border-grout p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 id={id} className="text-lg text-fg">
          {title}
        </h3>
        {action}
      </div>
      {children}
    </section>
  );
}

/** "Referral from Priya Nair", or where the application came from. */
function sourceText(application: ApplicationView): string {
  return application.source === "referral" && application.referredBy ? `Referral from ${application.referredBy}` : SOURCE_LABELS[application.source];
}

/**
 * The candidate drawer's Profile tab: how to reach the candidate (which HR
 * and admins may correct here), where the application came from and when,
 * the cover note, why it was closed (when it was), and the candidate's other
 * applications the viewer may see, each a link to its job's board.
 */
export function CandidateProfile({ application, timeZone, canEdit }: { application: ApplicationView; timeZone: string; canEdit: boolean }) {
  const { candidate, closed } = application;
  const [editing, setEditing] = useState(false);
  const editButton = useRef<HTMLButtonElement>(null);
  const backFromEditing = useRef(false);

  useEffect(() => {
    // The Edit button comes back once the form has gone, and takes focus again.
    if (!editing && backFromEditing.current) {
      backFromEditing.current = false;
      editButton.current?.focus();
    }
  }, [editing]);
  const facts: Fact[] = [
    {
      term: "Email",
      detail: (
        <a href={`mailto:${candidate.email}`} className="text-terracotta underline-offset-4 hover:underline">
          {candidate.email}
        </a>
      ),
    },
    { term: "Location", detail: candidate.location ?? <NotGiven /> },
    { term: "Applied", detail: formatDate(companyDateOf(application.appliedAt, timeZone)) },
    { term: "Source", detail: sourceText(application) },
  ];

  return (
    <div className="flex flex-col gap-4" data-testid="candidate-profile">
      <Section
        id={`profile-${application.id}`}
        title="Contact and application"
        action={
          canEdit &&
          !editing && (
            <Button ref={editButton} type="button" variant="secondary" size="sm" onClick={() => setEditing(true)}>
              <PenLine aria-hidden />
              Edit details
            </Button>
          )
        }
      >
        {editing ? (
          <CandidateDetailsForm
            applicationId={application.id}
            candidate={candidate}
            onDone={() => {
              backFromEditing.current = true;
              setEditing(false);
            }}
          />
        ) : (
          <FactList facts={facts} />
        )}
      </Section>

      {closed && (
        <Section id={`closed-${application.id}`} title={closed.stage === "rejected" ? "Why it was rejected" : "Why the candidate withdrew"}>
          <p className="text-md text-fg">{reasonLabel(closed.stage, closed.reason)}</p>
          {closed.note && <p className="text-md whitespace-pre-line text-fg-muted">{closed.note}</p>}
        </Section>
      )}

      <Section id={`cover-${application.id}`} title="Cover note">
        {application.coverNote ? <p className="text-md whitespace-pre-line text-fg">{application.coverNote}</p> : <NotGiven>No cover note.</NotGiven>}
      </Section>

      <Section id={`others-${application.id}`} title="Other applications">
        {application.otherApplications.length === 0 ? (
          <NotGiven>None that you can see.</NotGiven>
        ) : (
          <ul className="flex flex-col gap-3">
            {application.otherApplications.map((other) => (
              <li key={other.id} className="flex flex-wrap items-center justify-between gap-2">
                <span className="flex min-w-0 flex-col">
                  <Link href={`/app/recruiting/jobs/${other.jobId}?application=${other.id}`} className="text-md text-terracotta underline-offset-4 hover:underline">
                    {other.jobTitle}
                  </Link>
                  <span className="text-sm text-fg-muted">Applied {formatDate(companyDateOf(other.appliedAt, timeZone))}</span>
                </span>
                <StageBadge stage={other.stage} />
              </li>
            ))}
          </ul>
        )}
      </Section>
    </div>
  );
}
