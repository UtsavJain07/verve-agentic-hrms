import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import AskPoliciesPage, { metadata } from "@/app/(app)/app/knowledge/ask/page";
import { AskPanel } from "@/components/knowledge/ask/ask-panel";
import AskView from "@/components/knowledge/ask/ask-view";
import { getQueryClient } from "@/lib/query-client";

import { withMeta } from "../../support/ask";

vi.mock("@/lib/api/client", async () => (await import("../../support/talent")).apiClientMock(() => Promise.resolve(new Response(null, { status: 501 }))));
// The page shell is tested around a stand-in for the part that loads after it.
vi.mock("@/components/knowledge/ask/ask-loader", () => ({ AskLoader: () => <div data-testid="ask-loader" /> }));

describe("the Ask policies page", () => {
  it("prerenders its heading and title, with the conversation loading after it", () => {
    render(<AskPoliciesPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Ask policies" })).toBeTruthy();
    expect(screen.getByTestId("ask-loader")).toBeTruthy();
    expect(metadata.title).toBe("Ask policies");
  });

  it("runs the conversation with the shared query cache", async () => {
    withMeta(getQueryClient(), "live");
    render(<AskView />);
    expect(await screen.findByRole("textbox", { name: "Ask a question about the policies" })).toBeTruthy();
  });
});

describe("AskPanel", () => {
  it("loads the conversation about one policy into a drawer", async () => {
    withMeta(getQueryClient(), "replay");
    render(<AskPanel documentId="doc-1" compact />);
    expect(await screen.findByRole("textbox", { name: "Ask about this policy" })).toBeTruthy();
    expect(await screen.findByTestId("ai-mode-note")).toBeTruthy();
  });

  it("asks about every policy without a document", async () => {
    withMeta(getQueryClient(), "live");
    render(<AskPanel />);
    expect(await screen.findByRole("textbox", { name: "Ask a question about the policies" })).toBeTruthy();
  });
});
