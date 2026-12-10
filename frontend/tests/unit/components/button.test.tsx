import { createRef } from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Button } from "@/components/ui/button";

describe("Button", () => {
  it("is a real button with its variant recorded", () => {
    render(<Button variant="secondary">Save</Button>);
    const button = screen.getByRole("button", { name: "Save" });
    expect(button.getAttribute("data-slot")).toBe("button");
    expect(button.getAttribute("data-variant")).toBe("secondary");
  });

  it("with asChild, styles its child link instead of adding a button around it", () => {
    render(
      <Button asChild size="sm" className="w-fit">
        <a href="#team" className="own-class">
          See the team
        </a>
      </Button>,
    );
    const link = screen.getByRole("link", { name: "See the team" });
    expect(screen.queryByRole("button")).toBeNull();
    expect(link.getAttribute("href")).toBe("#team");
    expect(link.getAttribute("data-slot")).toBe("button");
    // The button's classes and the link's own class are both kept.
    expect(link.classList.contains("h-8")).toBe(true);
    expect(link.classList.contains("w-fit")).toBe(true);
    expect(link.classList.contains("own-class")).toBe(true);
  });

  it("with asChild, hands its ref to the child", () => {
    const ref = createRef<HTMLButtonElement>();
    render(
      <Button asChild ref={ref}>
        <a href="#status">Status</a>
      </Button>,
    );
    expect(ref.current).toBe(screen.getByRole("link", { name: "Status" }));
  });
});
