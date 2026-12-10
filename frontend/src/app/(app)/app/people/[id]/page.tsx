import { Suspense } from "react";
import type { Metadata } from "next";

import { Profile } from "@/components/profile/profile";
import { ProfileSkeleton } from "@/components/profile/profile-skeleton";

export const metadata: Metadata = {
  title: "Profile",
};

type Params = Promise<{ id: string }>;
type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/**
 * One person's profile. Everything on it depends on who is looking, so it
 * streams from the server per request behind a skeleton of the same shape.
 */
export default function ProfilePage({ params, searchParams }: { params: Params; searchParams: SearchParams }) {
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-8">
      <Suspense fallback={<ProfileSkeleton />}>
        <Profile params={params} searchParams={searchParams} />
      </Suspense>
    </div>
  );
}
