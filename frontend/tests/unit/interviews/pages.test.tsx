import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import InterviewPage from "@/app/(app)/app/recruiting/interviews/[id]/page";
import InterviewsPage from "@/app/(app)/app/recruiting/interviews/page";

vi.mock("@/components/recruiting/interviews/interviews-loader", () => ({ InterviewsLoader: () => <p>The lists load here.</p> }));
vi.mock("@/components/recruiting/interviews/interview-loader", () => ({ InterviewLoader: () => <p>The interview loads here.</p> }));

describe("the interview pages as the server renders them", () => {
  it("head the interviews page, with the lists below", () => {
    render(<InterviewsPage />);
    screen.getByRole("heading", { level: 1, name: "Interviews" });
    screen.getByText(/Times are India Standard Time\./);
    screen.getByText("The lists load here.");
  });

  it("head an interview's page, with the way back to the list", () => {
    render(<InterviewPage />);
    screen.getByRole("heading", { level: 1, name: "Interview" });
    expect(screen.getByRole("link", { name: "Interviews" }).getAttribute("href")).toBe("/app/recruiting/interviews");
    screen.getByText("The interview loads here.");
  });
});
