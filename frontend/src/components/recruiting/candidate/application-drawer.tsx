"use client";

import type { RefObject } from "react";
import { useQuery } from "@tanstack/react-query";

import { InlineProblem } from "@/components/feedback/inline-problem";
import type { CompanyDay } from "@/lib/recruiting/pipeline";
import { applicationOptions } from "@/lib/recruiting/queries";
import type { ApplicationView, MoveChoice } from "@/lib/recruiting/types";

import { CandidateDrawer } from "./candidate-drawer";

interface ApplicationDrawerProps {
  applicationId: string;
  day: CompanyDay;
  canSchedule: boolean;
  canManageOffers: boolean;
  canHire: boolean;
  canEditCandidate: boolean;
  canReplaceResume: boolean;
  onMove: (application: ApplicationView, choice: MoveChoice) => void;
  onHire: (application: ApplicationView) => void;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * The candidate drawer for the application named in the address. It opens at
 * once and fills in when the application arrives; after a move the
 * application is read again, so the drawer follows the board.
 */
export default function ApplicationDrawer({ applicationId, onMove, onHire, ...drawer }: ApplicationDrawerProps) {
  const application = useQuery(applicationOptions(applicationId));
  const view = application.data ?? null;
  return (
    <CandidateDrawer
      {...drawer}
      application={view}
      placeholder={application.isError ? <InlineProblem error={application.error} onRetry={() => void application.refetch()} /> : undefined}
      onMove={(choice) => {
        if (view) {
          onMove(view, choice);
        }
      }}
      onHire={() => {
        if (view) {
          onHire(view);
        }
      }}
    />
  );
}
