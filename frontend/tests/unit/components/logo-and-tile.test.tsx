import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Logo } from "@/components/verve/logo";
import { Tile } from "@/components/verve/tile";

describe("Logo", () => {
  it("is an image named Verve, drawn as a 3×3 mosaic with one agent tile", () => {
    const { container } = render(<Logo />);
    const logo = screen.getByRole("img", { name: "Verve" });
    expect(logo.tagName.toLowerCase()).toBe("svg");
    expect(container.querySelectorAll("rect")).toHaveLength(9);
    expect(container.querySelectorAll("rect[data-agent]")).toHaveLength(1);
  });

  it("takes a custom accessible name", () => {
    render(<Logo title="Verve home" />);
    expect(screen.getByRole("img", { name: "Verve home" })).toBeTruthy();
  });

  it("hides itself from assistive technology when decorative", () => {
    const { container } = render(<Logo decorative />);
    const svg = container.querySelector("svg");
    expect(svg?.getAttribute("aria-hidden")).toBe("true");
    expect(svg?.hasAttribute("role")).toBe(false);
    expect(svg?.hasAttribute("aria-label")).toBe(false);
    expect(screen.queryByRole("img")).toBeNull();
  });
});

describe("Tile", () => {
  it("renders its content inside a glazed tile by default", () => {
    const { container } = render(
      <Tile>
        <h3>Payroll</h3>
      </Tile>,
    );
    expect(screen.getByRole("heading", { name: "Payroll" })).toBeTruthy();
    expect(container.firstElementChild?.getAttribute("data-variant")).toBe("glazed");
    expect(container.querySelector(".tile-sweep")).not.toBeNull();
  });

  it("keeps its lighting layers away from assistive technology", () => {
    const { container } = render(<Tile accent="jade">Healthy</Tile>);
    const layers = container.querySelectorAll(".tile-glow, .tile-edge, .tile-sweep");
    expect(layers).toHaveLength(3);
    layers.forEach((layer) => expect(layer.getAttribute("aria-hidden")).toBe("true"));
  });

  it("draws an outline tile, for work still to come, without the light sweep", () => {
    const { container } = render(<Tile variant="outline">Coming</Tile>);
    expect(container.firstElementChild?.getAttribute("data-variant")).toBe("outline");
    expect(container.querySelector(".tile-sweep")).toBeNull();
  });

  it("passes props such as test ids and data attributes through", () => {
    render(
      <Tile data-testid="overall" data-state="operational">
        All good
      </Tile>,
    );
    expect(screen.getByTestId("overall").getAttribute("data-state")).toBe("operational");
  });
});
