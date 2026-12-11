import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RetryJobButton } from "@/components/admin/jobs/retry-job-button";

const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));

const router = vi.hoisted(() => ({ refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

beforeEach(() => {
  api.POST.mockReset();
  router.refresh.mockReset();
});

describe("RetryJobButton", () => {
  it("queues the job again, then reloads the list from the server", async () => {
    api.POST.mockImplementation(() => answer({ id: 42, status: "todo" }));
    render(<RetryJobButton jobId={42} task="deliver_email" />);

    fireEvent.click(screen.getByRole("button", { name: "Retry job 42, deliver_email" }));

    await waitFor(() => expect(router.refresh).toHaveBeenCalledTimes(1));
    expect(api.POST).toHaveBeenCalledWith("/admin/jobs/{job_id}/retry", { params: { path: { job_id: 42 } } });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says why when the API refuses, and leaves the list as it is", async () => {
    api.POST.mockImplementation(() =>
      answer({ type: "urn:verve:problem:conflict", title: "Conflict", status: 409, detail: "A copy of this job is already waiting." }, 409),
    );
    render(<RetryJobButton jobId={7} task="send_reminders" />);

    fireEvent.click(screen.getByRole("button", { name: "Retry job 7, send_reminders" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("That clashes with something else. A copy of this job is already waiting.");
    expect(router.refresh).not.toHaveBeenCalled();
    expect((screen.getByRole("button", { name: "Retry job 7, send_reminders" }) as HTMLButtonElement).disabled).toBe(false);
  });
});
