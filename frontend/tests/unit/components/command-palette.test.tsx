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

/** A manager may question the company's data, within their own team. */
const MANAGER: Viewer = {
  userId: "user-2",
  email: "manager@example.com",
  role: "manager",
  permissions: ["directory.read", "leave.apply", "leave.approve", "recruiting.read", "analytics.query"],
  employee: null,
};

/** HR sees the AI usage and its quality. */
const HR: Viewer = {
  userId: "user-3",
  email: "hr@example.com",
  role: "hr",
  permissions: ["directory.read", "leave.apply", "audit.read", "ai.quality.read"],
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

async function renderOpenPalette(viewer: Viewer = EMPLOYEE) {
  usePaletteStore.setState({ open: true, used: true });
  await act(async () => {
    render(
      <ThemeProvider>
        <ViewerProvider viewer={Promise.resolve(viewer)}>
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

describe("the command palette's analytics", () => {
  /** The labels of the options in one of the palette's groups. */
  function optionLabels(palette: HTMLElement, group: string): (string | null)[] {
    return within(within(palette).getByRole("group", { name: group })).getAllByRole("option").map((option) => option.textContent);
  }

  it("offers a manager the Analytics page after Departments, and Ask your data right after Ask Vera", async () => {
    const palette = await renderOpenPalette(MANAGER);
    const pages = optionLabels(palette, "Go to");
    expect(pages.slice(pages.indexOf("Departments"), pages.indexOf("Departments") + 2)).toEqual(["Departments", "Analytics"]);
    expect(optionLabels(palette, "Actions").slice(0, 2)).toEqual(["Ask Vera", "Ask your data"]);
  });

  it("opens the Analytics page ready for a question when Ask your data is chosen", async () => {
    const palette = await renderOpenPalette(MANAGER);
    await act(async () => {
      fireEvent.click(within(palette).getByRole("option", { name: "Ask your data" }));
    });
    expect(router.push).toHaveBeenCalledWith("/app/analytics?ask=1");
    expect(usePaletteStore.getState().open).toBe(false);
    expect(useCopilotStore.getState().isOpen).toBe(false);
  });

  it("goes to the Analytics page from the pages", async () => {
    const palette = await renderOpenPalette(MANAGER);
    await act(async () => {
      fireEvent.click(within(within(palette).getByRole("group", { name: "Go to" })).getByRole("option", { name: "Analytics" }));
    });
    expect(router.push).toHaveBeenCalledWith("/app/analytics");
  });

  it("offers neither the Analytics page nor Ask your data to an employee", async () => {
    const palette = await renderOpenPalette();
    expect(optionLabels(palette, "Go to")).toContain("Departments");
    expect(optionLabels(palette, "Go to")).not.toContain("Analytics");
    expect(optionLabels(palette, "Actions")).not.toContain("Ask your data");
  });
});

describe("the command palette's admin pages", () => {
  it("takes HR to Quality, listed right after AI usage", async () => {
    const palette = await renderOpenPalette(HR);
    const pages = within(within(palette).getByRole("group", { name: "Go to" }))
      .getAllByRole("option")
      .map((option) => option.textContent);
    expect(pages.slice(pages.indexOf("AI usage"), pages.indexOf("AI usage") + 2)).toEqual(["AI usage", "Quality"]);
    await act(async () => {
      fireEvent.click(within(palette).getByRole("option", { name: "Quality" }));
    });
    expect(router.push).toHaveBeenCalledWith("/app/admin/quality");
  });

  it("offers Quality to no one without ai.quality.read", async () => {
    const palette = await renderOpenPalette(MANAGER);
    expect(within(palette).queryByRole("option", { name: "Quality" })).toBeNull();
  });
});
