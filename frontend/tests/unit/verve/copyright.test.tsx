import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { SiteFooter } from "@/components/marketing/site-footer";
import { COPYRIGHT_NOTICE, Copyright, LICENSE_URL } from "@/components/verve/copyright";

describe("Copyright", () => {
  it("links the notice to the licence on GitHub", () => {
    render(<Copyright />);
    const link = screen.getByRole("link", { name: "© 2026 Utsav Jain. All rights reserved." });
    expect(link.getAttribute("href")).toBe("https://github.com/UtsavJain07/verve-agentic-hrms/blob/main/LICENSE");
    expect(LICENSE_URL.endsWith("/blob/main/LICENSE")).toBe(true);
  });

  it("keeps the caller's classes with its own", () => {
    const { container } = render(<Copyright className="mt-2" />);
    const paragraph = container.querySelector("p");
    expect(paragraph?.className).toContain("mt-2");
    expect(paragraph?.className).toContain("text-fg-muted");
  });
});

describe("SiteFooter", () => {
  it("shows the release and the copyright notice", () => {
    render(<SiteFooter version="0.7.0" />);
    const footer = screen.getByRole("contentinfo");
    expect(footer.textContent).toContain("v0.7.0");
    expect(screen.getByRole("link", { name: COPYRIGHT_NOTICE }).getAttribute("href")).toBe(LICENSE_URL);
  });
});
