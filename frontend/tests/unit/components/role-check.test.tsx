import { Suspense } from "react";
import { act, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { RoleCheck } from "@/components/session/role-check";
import { ViewerProvider } from "@/components/session/viewer-provider";
import type { Permission, Role } from "@/lib/api/types";
import type { Viewer } from "@/lib/session/viewer";

function viewer(role: Role, permissions: Permission[]): Viewer {
  return { userId: "user-1", email: `${role}@example.com`, role, permissions, employee: null };
}

/** The 9-box's check, as a page part renders it, for `who` (a viewer, or a promise of one still on its way). */
function NineBoxPart({ who }: { who: Promise<Viewer | null> }) {
  return (
    <ViewerProvider viewer={who}>
      <Suspense fallback={<p>Loading the 9-box</p>}>
        <RoleCheck permission="performance.calibrate" refusal="The 9-box is for managers, HR and admins.">
          <p>The board</p>
        </RoleCheck>
      </Suspense>
    </ViewerProvider>
  );
}

describe("RoleCheck", () => {
  it("shows the part to a viewer whose role allows it", async () => {
    await act(async () => {
      render(<NineBoxPart who={Promise.resolve(viewer("manager", ["leave.approve", "performance.calibrate"]))} />);
    });

    expect(screen.getByText("The board")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "This page is not part of your role" })).toBeNull();
  });

  it("refuses anyone else with the page's sentence and a way back, and never shows the part", async () => {
    await act(async () => {
      render(<NineBoxPart who={Promise.resolve(viewer("employee", ["directory.read", "leave.apply"]))} />);
    });

    expect(screen.getByRole("heading", { name: "This page is not part of your role" })).toBeTruthy();
    expect(screen.getByText("The 9-box is for managers, HR and admins.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Back to the Command Center" }).getAttribute("href")).toBe("/app");
    expect(screen.queryByText("The board")).toBeNull();
  });

  it("waits for the viewer before deciding, showing the part's skeleton meanwhile", async () => {
    let arrive: (value: Viewer) => void = () => {};
    const who = new Promise<Viewer | null>((resolve) => {
      arrive = resolve;
    });
    await act(async () => {
      render(<NineBoxPart who={who} />);
    });

    expect(screen.getByText("Loading the 9-box")).toBeTruthy();
    expect(screen.queryByText("The board")).toBeNull();

    await act(async () => {
      arrive(viewer("hr", ["performance.manage", "performance.calibrate"]));
      await who;
    });

    expect(screen.getByText("The board")).toBeTruthy();
    expect(screen.queryByText("Loading the 9-box")).toBeNull();
  });
});
