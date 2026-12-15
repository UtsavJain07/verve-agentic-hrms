import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import CommandPalette from "@/components/command/command-palette";
import { usePaletteStore } from "@/components/command/palette-store";
import { ViewerProvider } from "@/components/session/viewer-provider";
import { ThemeProvider } from "@/components/theme/theme-provider";
import { useCopilotStore } from "@/lib/copilot/store";
import type { Viewer } from "@/lib/session/viewer";

const router = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router, usePathname: () => "/app" }));

const EMPLOYEE: Viewer = {
  userId: "user-1",
  email: "employee@example.com",
  role: "employee",
  permissions: ["directory.read", "leave.apply"],
  employee: null,
};

beforeAll(() => {
  // cmdk scrolls the highlighted item into view, which jsdom cannot do.
  Element.prototype.scrollIntoView = vi.fn();
});

beforeEach(() => {
  router.push.mockReset();
  usePaletteStore.setState({ open: false, used: false, returnFocus: null });
  useCopilotStore.setState({ isOpen: false, threadId: null, lastRunId: null });
});

async function renderOpenPalette() {
  usePaletteStore.setState({ open: true, used: true });
  await act(async () => {
    render(
      <ThemeProvider>
        <ViewerProvider viewer={Promise.resolve(EMPLOYEE)}>
          <CommandPalette />
        </ViewerProvider>
      </ThemeProvider>,
    );
  });
  return screen.getByRole("dialog", { name: "Command palette" });
}

describe("the command palette", () => {
  it("offers to ask Vera first among the actions, drawn with the agent mark", async () => {
    const palette = await renderOpenPalette();
    const actions = within(palette).getByRole("group", { name: "Actions" });
    const [first] = within(actions).getAllByRole("option");
    expect(first?.textContent).toBe("Ask Vera");
    expect(first?.querySelector(".bg-lapis")).not.toBeNull();
  });

  it("closes itself and opens Vera's drawer when Ask Vera is chosen", async () => {
    const palette = await renderOpenPalette();
    await act(async () => {
      fireEvent.click(within(palette).getByRole("option", { name: "Ask Vera" }));
    });
    expect(useCopilotStore.getState().isOpen).toBe(true);
    expect(usePaletteStore.getState().open).toBe(false);
    expect(router.push).not.toHaveBeenCalled();
  });

  it("goes to Vera's page and to the approvals inbox, which every role has", async () => {
    const palette = await renderOpenPalette();
    const pages = within(palette).getByRole("group", { name: "Go to" });
    const labels = within(pages).getAllByRole("option").map((option) => option.textContent);
    expect(labels.slice(0, 2)).toEqual(["Command Center", "Vera"]);
    expect(labels).toContain("Approvals");
    expect(within(pages).getByRole("option", { name: "Vera" }).querySelector(".bg-lapis")).not.toBeNull();

    await act(async () => {
      fireEvent.click(within(pages).getByRole("option", { name: "Vera" }));
    });
    expect(router.push).toHaveBeenCalledWith("/app/vera");
    expect(useCopilotStore.getState().isOpen).toBe(false);
  });
});
