import Link from "next/link";
import { Users } from "lucide-react";

import { Button } from "@/components/ui/button";
import { getViewer } from "@/lib/server/viewer";
import { can } from "@/lib/session/viewer";

/** A link to the team board, for the people who lead a team; nothing for everyone else. */
export async function TeamBoardLink() {
  const viewer = await getViewer();
  if (viewer === null || !can(viewer, "leave.approve")) {
    return null;
  }
  return (
    <Button asChild variant="secondary">
      <Link href="/app/attendance/team">
        <Users aria-hidden />
        Team board
      </Link>
    </Button>
  );
}
