import Link from "next/link";

import { TileAvatar, type TileAvatarSize } from "@/components/verve/tile-avatar";
import type { EmployeeCard } from "@/lib/api/types";

/** How many avatars take part in the table ⇄ tiles morph; more would slow the transition down. */
export const MORPHING_AVATARS = 24;

/**
 * A person's avatar, name and a second line, linking to their profile. With
 * `stretch`, the link's click area covers the whole row or card around it
 * (which must be `position: relative`).
 */
export function PersonLink({
  person,
  detail,
  size = "sm",
  morph = false,
  stretch = false,
}: {
  person: EmployeeCard;
  detail: string;
  size?: TileAvatarSize;
  /** Name the avatar for view transitions, so it glides between the table and the tiles. */
  morph?: boolean;
  stretch?: boolean;
}) {
  return (
    <span className="flex min-w-0 items-center gap-3">
      <span style={morph ? { viewTransitionName: `person-${person.id}` } : undefined} className="shrink-0">
        <TileAvatar name={person.name} color={person.tile_color} size={size} />
      </span>
      <span className="flex min-w-0 flex-col">
        <Link
          href={`/app/people/${person.id}`}
          className={
            stretch
              ? "truncate rounded-[4px] font-medium text-fg after:absolute after:inset-0 after:content-[''] hover:underline"
              : "truncate rounded-[4px] font-medium text-fg hover:underline"
          }
        >
          {person.name}
        </Link>
        <span className="truncate text-sm text-fg-muted">{detail}</span>
      </span>
    </span>
  );
}
