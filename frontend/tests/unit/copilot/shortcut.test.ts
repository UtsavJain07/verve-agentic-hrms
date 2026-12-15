import { describe, expect, it } from "vitest";

import { COMPOSER_ATTRIBUTE, isCopilotShortcut, isOtherField } from "@/lib/copilot/shortcut";

function key(init: KeyboardEventInit) {
  return new KeyboardEvent("keydown", init);
}

describe("the ⌘J shortcut", () => {
  it("is J with ⌘ or Ctrl, in either case, without Alt or Shift", () => {
    expect(isCopilotShortcut(key({ key: "j", metaKey: true }))).toBe(true);
    expect(isCopilotShortcut(key({ key: "J", ctrlKey: true }))).toBe(true);
    expect(isCopilotShortcut(key({ key: "j" }))).toBe(false);
    expect(isCopilotShortcut(key({ key: "j", metaKey: true, shiftKey: true }))).toBe(false);
    expect(isCopilotShortcut(key({ key: "j", ctrlKey: true, altKey: true }))).toBe(false);
    expect(isCopilotShortcut(key({ key: "k", metaKey: true }))).toBe(false);
  });

  it("leaves fields that take typing alone, except Vera's own message boxes", () => {
    const input = document.createElement("input");
    const select = document.createElement("select");
    const editable = document.createElement("div");
    editable.contentEditable = "true";
    const composer = document.createElement("textarea");
    composer.setAttribute(COMPOSER_ATTRIBUTE, "drawer");
    expect(isOtherField(input)).toBe(true);
    expect(isOtherField(select)).toBe(true);
    expect(isOtherField(composer)).toBe(false);
    expect(isOtherField(document.createElement("button"))).toBe(false);
    expect(isOtherField(null)).toBe(false);
    // jsdom does not compute isContentEditable from the attribute; the browser does.
    Object.defineProperty(editable, "isContentEditable", { value: true });
    expect(isOtherField(editable)).toBe(true);
  });
});
