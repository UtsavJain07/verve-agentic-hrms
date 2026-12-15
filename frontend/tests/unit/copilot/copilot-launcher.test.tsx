import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CopilotLauncher } from "@/components/copilot/copilot-launcher";
import { MEMORY_KEY } from "@/lib/copilot/memory";
import { COMPOSER_ATTRIBUTE } from "@/lib/copilot/shortcut";
import { useCopilotStore } from "@/lib/copilot/store";

vi.mock("@/components/copilot/copilot-drawer", () => ({ default: () => <div data-testid="copilot-drawer-host" /> }));

beforeEach(() => {
  useCopilotStore.setState({ isOpen: false, used: false, threadId: null, lastRunId: null, waiting: false, returnFocus: null });
  window.history.replaceState(null, "", "/app/leave");
  window.sessionStorage.clear();
});

function pressShortcut(target: EventTarget = window, init: KeyboardEventInit = { key: "j", metaKey: true }) {
  const event = new KeyboardEvent("keydown", { ...init, bubbles: true, cancelable: true });
  act(() => {
    target.dispatchEvent(event);
  });
  return event;
}

describe("the Ask Vera launcher", () => {
  it("is a button named Ask Vera that opens a dialog, with the agent mark hidden from screen readers", () => {
    render(<CopilotLauncher />);
    const button = screen.getByRole("button", { name: /^Ask Vera/ });
    expect(button.getAttribute("type")).toBe("button");
    expect(button.getAttribute("aria-haspopup")).toBe("dialog");
    expect(button.getAttribute("aria-keyshortcuts")).toBe("Meta+J Control+J");
    expect(button.querySelector(".bg-lapis")?.getAttribute("aria-hidden")).toBe("true");
  });

  it("does not load the drawer with the page", () => {
    render(<CopilotLauncher />);
    expect(screen.queryByTestId("copilot-drawer-host")).toBeNull();
    expect(useCopilotStore.getState().used).toBe(false);
  });

  it("loads the drawer, closed, when the tab remembers a run, so the dot can come back after a reload", async () => {
    window.sessionStorage.setItem(MEMORY_KEY, JSON.stringify({ threadId: null, lastRunId: "0193a7c2-0000-7000-8000-0000000000b2" }));
    render(<CopilotLauncher />);
    expect(await screen.findByTestId("copilot-drawer-host")).toBeTruthy();
    expect(useCopilotStore.getState()).toMatchObject({ used: true, isOpen: false });
  });

  it("does not load the drawer for a remembered conversation without a run, or for unreadable memory", () => {
    window.sessionStorage.setItem(MEMORY_KEY, JSON.stringify({ threadId: "0193a7c2-0000-7000-8000-0000000000a1", lastRunId: null }));
    const { unmount } = render(<CopilotLauncher />);
    expect(useCopilotStore.getState().used).toBe(false);
    unmount();
    window.sessionStorage.setItem(MEMORY_KEY, "{not json");
    render(<CopilotLauncher />);
    expect(useCopilotStore.getState().used).toBe(false);
    expect(screen.queryByTestId("copilot-drawer-host")).toBeNull();
  });

  it("opens the drawer on a click, loading it then, and closes it on the next", async () => {
    render(<CopilotLauncher />);
    const button = screen.getByRole("button", { name: /^Ask Vera/ });
    fireEvent.click(button);
    expect(useCopilotStore.getState()).toMatchObject({ isOpen: true, used: true, returnFocus: button });
    expect(await screen.findByTestId("copilot-drawer-host")).toBeTruthy();
    fireEvent.click(button);
    expect(useCopilotStore.getState().isOpen).toBe(false);
    expect(screen.getByTestId("copilot-drawer-host")).toBeTruthy();
  });

  it("leaves the conversation alone when it opens and closes the drawer", () => {
    useCopilotStore.setState({ threadId: "0193a7c2-0000-7000-8000-0000000000a1" });
    render(<CopilotLauncher />);
    fireEvent.click(screen.getByRole("button", { name: /^Ask Vera/ }));
    expect(useCopilotStore.getState()).toMatchObject({ isOpen: true, threadId: "0193a7c2-0000-7000-8000-0000000000a1" });
  });

  it("marks itself once the shortcut is listened for, and drops the mark when it goes", () => {
    const { unmount } = render(<CopilotLauncher />);
    const button = screen.getByRole("button", { name: /^Ask Vera/ });
    expect(button.getAttribute("data-shortcut")).toBe("ready");
    unmount();
    expect(button.getAttribute("data-shortcut")).toBeNull();
  });

  it("toggles the drawer with ⌘J or Ctrl+J, and keeps the browser's own use of the keys out of it", () => {
    render(<CopilotLauncher />);
    const event = pressShortcut();
    expect(event.defaultPrevented).toBe(true);
    expect(useCopilotStore.getState().isOpen).toBe(true);
    pressShortcut(window, { key: "j", ctrlKey: true });
    expect(useCopilotStore.getState().isOpen).toBe(false);
  });

  it("leaves ⌘J to a field being typed in, but not to Vera's own message box", () => {
    render(
      <>
        <CopilotLauncher />
        <input aria-label="Reason" />
        <textarea aria-label="Message Vera" {...{ [COMPOSER_ATTRIBUTE]: "drawer" }} />
      </>,
    );
    const ignored = pressShortcut(screen.getByRole("textbox", { name: "Reason" }));
    expect(ignored.defaultPrevented).toBe(false);
    expect(useCopilotStore.getState().isOpen).toBe(false);
    useCopilotStore.setState({ isOpen: true, used: true });
    pressShortcut(screen.getByRole("textbox", { name: "Message Vera" }));
    expect(useCopilotStore.getState().isOpen).toBe(false);
  });

  it("on the Vera page, puts focus in the page's message box instead, closing the drawer if it is open", () => {
    window.history.replaceState(null, "", "/app/vera");
    render(
      <>
        <CopilotLauncher />
        <textarea aria-label="Message Vera" {...{ [COMPOSER_ATTRIBUTE]: "page" }} />
      </>,
    );
    const box = screen.getByRole("textbox", { name: "Message Vera" });
    pressShortcut();
    expect(document.activeElement).toBe(box);
    expect(useCopilotStore.getState().isOpen).toBe(false);

    useCopilotStore.setState({ isOpen: true, used: true });
    pressShortcut();
    expect(useCopilotStore.getState()).toMatchObject({ isOpen: false, returnFocus: box });
  });

  it("shows a dot, and says so, while a proposal waits for approval and the drawer is closed", () => {
    render(<CopilotLauncher />);
    act(() => useCopilotStore.setState({ waiting: true }));
    const button = screen.getByRole("button", { name: /^Ask Vera\s*, a proposal waits for your approval/ });
    expect(button.dataset.waiting).toBe("true");
    act(() => useCopilotStore.setState({ isOpen: true, used: true }));
    expect(screen.getByRole("button", { name: /^Ask Vera/ }).dataset.waiting).toBeUndefined();
  });

  it.each([
    ["Mozilla/5.0 (Macintosh; Intel Mac OS X 15_5) AppleWebKit/605.1.15", "⌘J"],
    ["Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36", "Ctrl J"],
  ])("writes the shortcut the way this device types it (%s)", (userAgent, expected) => {
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue(userAgent);
    render(<CopilotLauncher />);
    expect(screen.getByText(expected).tagName).toBe("KBD");
  });
});
