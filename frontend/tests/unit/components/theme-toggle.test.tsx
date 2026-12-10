import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ThemeProvider } from "@/components/theme/theme-provider";
import { ThemeToggle } from "@/components/theme/theme-toggle";
import { THEME_STORAGE_KEY } from "@/lib/theme";

function renderToggle() {
  return render(
    <ThemeProvider>
      <ThemeToggle />
    </ThemeProvider>,
  );
}

describe("ThemeToggle", () => {
  it("is a labelled group of three native radio buttons, dark by default", () => {
    renderToggle();
    expect(screen.getByRole("group", { name: "Theme" })).toBeTruthy();
    const dark = screen.getByRole<HTMLInputElement>("radio", { name: "Dark" });
    expect(dark.checked).toBe(true);
    expect(screen.getByRole("radio", { name: "Light" })).toBeTruthy();
    expect(screen.getByRole("radio", { name: "System" })).toBeTruthy();
  });

  it("switches and saves the theme", () => {
    renderToggle();
    fireEvent.click(screen.getByRole("radio", { name: "Light" }));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
    expect(screen.getByRole<HTMLInputElement>("radio", { name: "Light" }).checked).toBe(true);
  });

  it("starts from a saved choice", () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, "system");
    renderToggle();
    expect(screen.getByRole<HTMLInputElement>("radio", { name: "System" }).checked).toBe(true);
  });
});
