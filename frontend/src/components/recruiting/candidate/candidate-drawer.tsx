"use client";

import { useRef, useState, type ReactNode, type RefObject } from "react";
import { ArrowRightLeft, BadgeCheck } from "lucide-react";
import { Tabs } from "radix-ui";

import { InterviewPanel } from "@/components/recruiting/interviews/interview-panel";
import { OfferPanel } from "@/components/recruiting/offers/offer-panel";
import { MoveDialog } from "@/components/recruiting/pipeline/move-dialog";
import { StageBadge } from "@/components/recruiting/pipeline/stage-badge";
import { ScorecardsPanel } from "@/components/recruiting/scorecards/scorecards-panel";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { Skeleton } from "@/components/ui/skeleton";
import { formatDate } from "@/lib/people/dates";
import { companyDateOf, daysInStage, daysText, type CompanyDay } from "@/lib/recruiting/pipeline";
import { allowedMove, isClosedStage, legalStages, moveAnnouncement, stageLabel } from "@/lib/recruiting/stages";
import type { ApplicationView, MoveChoice } from "@/lib/recruiting/types";

import { CandidateProfile } from "./candidate-profile";
import { ResumePanel } from "./resume-panel";
import { TimelinePanel } from "./timeline-panel";

type DrawerTab = "profile" | "resume" | "timeline" | "interviews" | "scorecards" | "offer";

const TABS: readonly { value: DrawerTab; label: string }[] = [
  { value: "profile", label: "Profile" },
  { value: "resume", label: "Resume" },
  { value: "timeline", label: "Timeline" },
  { value: "interviews", label: "Interviews" },
  { value: "scorecards", label: "Scorecards" },
  { value: "offer", label: "Offer" },
];

/* The approvals inbox's tabs, kept inside a row that scrolls sideways on a phone. */
const TRIGGER =
  "relative inline-flex h-11 shrink-0 cursor-pointer items-center px-3 text-md whitespace-nowrap text-fg-muted hover:text-fg data-[state=active]:text-fg after:absolute after:inset-x-2 after:bottom-0 after:h-0.5 after:rounded-full after:bg-terracotta after:opacity-0 data-[state=active]:after:opacity-100";

interface CandidateDrawerProps {
  /** The application, or null while it loads (the drawer opens at once, with `placeholder` inside). */
  application: ApplicationView | null;
  /** What the drawer shows until the application is there: a skeleton, or why it could not be read. */
  placeholder?: ReactNode;
  /** The company's today, for the time the application has spent in its stage. */
  day: CompanyDay;
  /** Whether the viewer may schedule this application's interviews: the job's hiring manager, HR and admins. */
  canSchedule: boolean;
  /** Whether the viewer may see and manage offers (compensation.write, which every offer route needs): the Offer tab is theirs alone. */
  canManageOffers: boolean;
  /** Whether the viewer may hire (compensation.write, which the hire route needs); Hire also needs the API to allow it (an accepted offer). */
  canHire: boolean;
  /** Whether the viewer may correct the candidate's details (recruiting.manage: HR and admins). */
  canEditCandidate: boolean;
  /** Whether the viewer may replace the resume file: HR and admins. */
  canReplaceResume: boolean;
  /** A legal move chosen from the Move list: the page moves the application and its card. */
  onMove: (choice: MoveChoice) => void;
  /** Hire, or Hired chosen from the Move list: the page opens the hire dialog. */
  onHire: () => void;
  onClose: () => void;
  /** Where focus returns when the drawer closes, usually the card that opened it. */
  returnFocus?: RefObject<HTMLElement | null>;
}

/** "In Screening for 4 days.", or the day a closed or hired application got there. */
function stageSentence(application: ApplicationView, day: CompanyDay): string {
  const label = stageLabel(application.stage);
  if (application.stage === "hired" || isClosedStage(application.stage)) {
    return `${label} on ${formatDate(companyDateOf(application.stageEnteredAt, day.timeZone))}.`;
  }
  const days = daysInStage(application, day);
  return days === 0 ? `In ${label} since today.` : `In ${label} for ${daysText(days)}.`;
}

/**
 * One application, opened from its card: the stage with Move and Hire on
 * top, then tabs for the profile, the resume's text, the timeline, the
 * interviews, the scorecards and (for HR) the offer. Only the open tab is
 * mounted, so a tab's data is fetched when it is first looked at. A move
 * made here is announced in the drawer itself, since the board's
 * announcements are hidden while the drawer is open.
 */
export function CandidateDrawer({ application, placeholder, day, onClose, returnFocus, ...details }: CandidateDrawerProps) {
  return (
    <Drawer
      eyebrow={application?.jobTitle}
      title={application?.candidate.name ?? "Candidate"}
      description={application ? stageSentence(application, day) : "Opening the application."}
      onClose={onClose}
      returnFocus={returnFocus}
      className="md:w-[min(40rem,100vw)]"
    >
      {application ? <CandidateDetails application={application} day={day} {...details} /> : (placeholder ?? <DetailsSkeleton />)}
    </Drawer>
  );
}

function DetailsSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-4">
      <span className="sr-only">Loading the application</span>
      <Skeleton className="h-8 w-40" />
      <Skeleton className="h-11" />
      <Skeleton className="h-64 rounded-card" />
    </div>
  );
}

type CandidateDetailsProps = Omit<CandidateDrawerProps, "application" | "placeholder" | "onClose" | "returnFocus"> & { application: ApplicationView };

function CandidateDetails({ application, day, canSchedule, canManageOffers, canHire: mayHire, canEditCandidate, canReplaceResume, onMove, onHire }: CandidateDetailsProps) {
  const moveButton = useRef<HTMLButtonElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const hireNext = useRef(false);
  const [tab, setTab] = useState<DrawerTab>("profile");
  const [moving, setMoving] = useState(false);
  const [message, setMessage] = useState("");
  const { candidate } = application;
  const canMove = legalStages(application).length > 0;
  const canHire = mayHire && allowedMove(application, "hired")?.via === "hire";
  const tabs = TABS.filter((item) => item.value !== "offer" || canManageOffers);

  /** Once the Move list has closed: focus goes back to Move, and then the hire dialog opens if Hired was chosen. */
  function moveClosed() {
    if (hireNext.current) {
      // Focus is on Move before the hire dialog opens, so closing that dialog comes back to it.
      hireNext.current = false;
      (moveButton.current ?? stageRef.current)?.focus();
      onHire();
      return;
    }
    // After a move the Move button is gone if the application has nowhere left to go; its stage takes focus instead.
    requestAnimationFrame(() => (moveButton.current ?? stageRef.current)?.focus());
  }

  return (
    <>
      <div className="flex flex-col gap-5" data-testid="candidate-drawer">
        <div className="flex flex-wrap items-center gap-3">
          <div ref={stageRef} tabIndex={-1} className="rounded-tile outline-none focus-visible:ring-2 focus-visible:ring-terracotta">
            <span className="sr-only">Stage: </span>
            <StageBadge stage={application.stage} />
          </div>
          {(canHire || canMove) && (
            <div className="ml-auto flex flex-wrap gap-2">
              {canHire && (
                <Button type="button" size="sm" onClick={onHire}>
                  <BadgeCheck aria-hidden />
                  Hire
                </Button>
              )}
              {canMove && (
                <Button ref={moveButton} type="button" variant="secondary" size="sm" aria-haspopup="dialog" onClick={() => setMoving(true)} data-testid="drawer-move">
                  <ArrowRightLeft aria-hidden />
                  Move
                </Button>
              )}
            </div>
          )}
        </div>

        <p role="status" className="sr-only" data-testid="drawer-announcement">
          {message}
        </p>

        <Tabs.Root value={tab} onValueChange={(value) => setTab(value as DrawerTab)} className="flex flex-col gap-5">
          <Tabs.List aria-label={`About ${candidate.name}`} className="flex overflow-x-auto border-b border-grout">
            {tabs.map((item) => (
              <Tabs.Trigger key={item.value} value={item.value} className={TRIGGER}>
                {item.label}
              </Tabs.Trigger>
            ))}
          </Tabs.List>
          <Tabs.Content value="profile">
            <CandidateProfile application={application} timeZone={day.timeZone} canEdit={canEditCandidate} />
          </Tabs.Content>
          <Tabs.Content value="resume">
            <ResumePanel applicationId={application.id} canReplace={canReplaceResume} />
          </Tabs.Content>
          <Tabs.Content value="timeline">
            <TimelinePanel applicationId={application.id} />
          </Tabs.Content>
          <Tabs.Content value="interviews">
            <InterviewPanel applicationId={application.id} canSchedule={canSchedule} />
          </Tabs.Content>
          <Tabs.Content value="scorecards">
            <ScorecardsPanel applicationId={application.id} />
          </Tabs.Content>
          {canManageOffers && (
            <Tabs.Content value="offer">
              <OfferPanel applicationId={application.id} canManage={canManageOffers} />
            </Tabs.Content>
          )}
        </Tabs.Root>
      </div>

      {moving && (
        <MoveDialog
          card={{ name: candidate.name, stage: application.stage, allowedMoves: application.allowedMoves }}
          onMove={(choice) => {
            onMove(choice);
            setMessage(moveAnnouncement(candidate.name, choice.to));
            setMoving(false);
          }}
          onHire={() => {
            hireNext.current = true;
            setMoving(false);
          }}
          onClose={() => setMoving(false)}
          onClosed={moveClosed}
        />
      )}
    </>
  );
}
