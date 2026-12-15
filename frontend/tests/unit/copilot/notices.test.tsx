import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { InterruptedCard } from "@/components/copilot/interrupted-card";
import { PartialNotice } from "@/components/copilot/partial-notice";
import { PausedCard } from "@/components/copilot/paused-card";
import { QueueNotice } from "@/components/copilot/queue-notice";
import { ReconnectingBanner } from "@/components/copilot/reconnecting-banner";

import { RUN_ID, json, run } from "../../support/copilot";
import { fakeApi, problemResponse, testQueryClient, type FakeApi } from "../../support/talent";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));
vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock((request) => network.fetch(request)));

let api: FakeApi;

beforeEach(() => {
  api = fakeApi();
  network.fetch = (request) => api.fetch(request);
});

describe("the notices around an answer", () => {
  it("says the run's place in the queue, and nothing for a run that starts at once", () => {
    const { rerender } = render(<QueueNotice queue={{ position: 2, waitSeconds: 20 }} />);
    expect(screen.getByRole("status").textContent).toBe("You are number 2 in line; about 20 seconds.");
    rerender(<QueueNotice queue={{ position: 1, waitSeconds: 0 }} />);
    expect(screen.queryByTestId("queue-notice")).toBeNull();
    rerender(<QueueNotice queue={null} />);
    expect(screen.queryByTestId("queue-notice")).toBeNull();
  });

  it("says it is reconnecting only while the stream waits to try again", () => {
    const { rerender } = render(<ReconnectingBanner stream="open" />);
    expect(screen.queryByTestId("reconnecting-banner")).toBeNull();
    rerender(<ReconnectingBanner stream="waiting" />);
    expect(screen.getByTestId("reconnecting-banner").textContent).toContain("Reconnecting to Vera");
  });

  it("explains a pause and links to the pages that do it by hand", () => {
    render(<PausedCard links={[{ label: "Apply for leave", href: "/app/leave" }]} />);
    expect(screen.getByRole("heading", { name: "AI paused" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Apply for leave" }).getAttribute("href")).toBe("/app/leave");
  });

  it("lists what the API says about a partial answer", () => {
    const { rerender } = render(<PartialNotice notices={[{ kind: "partial", text: "Vera reached its limit for one answer." }]} />);
    expect(screen.getByRole("list", { name: "About this answer" }).textContent).toBe("Vera reached its limit for one answer.");
    rerender(<PartialNotice notices={[]} />);
    expect(screen.queryByTestId("answer-notices")).toBeNull();
  });
});

describe("an interrupted answer", () => {
  function renderCard(onResumed = vi.fn()) {
    render(
      <QueryClientProvider client={testQueryClient()}>
        <InterruptedCard runId={RUN_ID} onResumed={onResumed} />
      </QueryClientProvider>,
    );
    return onResumed;
  }

  it("resumes the run and carries on reading it", async () => {
    api.on("POST", new RegExp(`^/copilot/runs/${RUN_ID}/resume$`), () => json(run({ status: "queued" })));
    const onResumed = renderCard();
    expect(screen.getByRole("region", { name: "Answer interrupted" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Resume" }));
    await waitFor(() => expect(onResumed).toHaveBeenCalledTimes(1));
    expect(screen.getByRole("button", { name: "Resume" }).hasAttribute("disabled")).toBe(true);
  });

  it("says why it could not resume", async () => {
    api.on("POST", /\/resume$/, () => problemResponse(409, "run-not-interrupted"));
    renderCard();
    fireEvent.click(screen.getByRole("button", { name: "Resume" }));
    expect((await screen.findByRole("alert")).textContent).toContain("There is nothing to resume.");
  });
});
