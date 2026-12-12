import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import ComposerDrawer, { type ComposerRequests } from "@/components/announcements/composer-drawer";
import { isoToLocalInput } from "@/lib/announcements/composer";
import { toPostView } from "@/lib/announcements/mappers";
import type { PostView } from "@/lib/announcements/types";
import { ProblemError } from "@/lib/problem";

import { announcementSource } from "../../support/talent";

const NOW = Date.parse("2026-12-10T10:00:00Z");
const DEPARTMENTS = [
  { id: "d-people", name: "People" },
  { id: "d-eng", name: "Engineering" },
];
const LOCATIONS = [{ id: "l-blr", name: "Bengaluru" }];

function post(id: string, overrides: Parameters<typeof announcementSource>[1] = {}): PostView {
  return toPostView(announcementSource(id, overrides));
}

/** Requests that answer as the API would: create gives a draft, publish puts it out or schedules it. */
function fakeRequests() {
  return {
    create: vi.fn<ComposerRequests["create"]>(async (fields) =>
      post("p-new", { title: fields.title, body_md: fields.body_md, priority: fields.priority, audience: fields.audience, audience_ids: fields.audience_ids, status: "draft", published_at: null }),
    ),
    update: vi.fn<ComposerRequests["update"]>(async (current, patch) => ({
      ...current,
      ...(patch.title !== undefined ? { title: patch.title } : {}),
      ...(patch.body_md !== undefined ? { body: patch.body_md } : {}),
      ...(patch.pinned !== undefined ? { pinned: patch.pinned } : {}),
      version: current.version + 1,
    })),
    publish: vi.fn<ComposerRequests["publish"]>(async (current, fields) => ({
      ...current,
      status: fields.publish_at ? "scheduled" : "published",
      publishAt: fields.publish_at ?? null,
      publishedAt: fields.publish_at ? null : "2026-12-10T10:00:00Z",
      pinned: fields.pinned,
      version: current.version + 1,
    })),
  };
}

function renderComposer(current: PostView | null = null, requests = fakeRequests()) {
  const props = { post: current, departments: DEPARTMENTS, locations: LOCATIONS, requests, now: () => NOW, onSaved: vi.fn(), onStale: vi.fn(), onClose: vi.fn() };
  render(<ComposerDrawer {...props} />);
  return props;
}

function write(title: string, text: string) {
  fireEvent.change(screen.getByLabelText("Title"), { target: { value: title } });
  fireEvent.change(screen.getByLabelText("Text"), { target: { value: text } });
}

function choose(name: string) {
  fireEvent.click(screen.getByRole("radio", { name }));
}

function submit(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}

describe("writing a new post", () => {
  it("creates it as a draft, then publishes it", async () => {
    const props = renderComposer();
    expect(screen.getByRole("dialog", { name: "New post" })).toBeTruthy();
    write("Office closed on Friday", "The office is **closed**.");
    submit("Publish");

    await waitFor(() => expect(props.onSaved).toHaveBeenCalled());
    expect(props.requests.create).toHaveBeenCalledWith({
      title: "Office closed on Friday",
      body_md: "The office is **closed**.",
      priority: "normal",
      audience: "everyone",
      audience_ids: [],
    });
    expect(props.requests.publish).toHaveBeenCalledWith(expect.objectContaining({ id: "p-new", status: "draft" }), { pinned: false });
    expect(props.onSaved).toHaveBeenCalledWith(expect.objectContaining({ id: "p-new", status: "published" }), true);
  });

  it("checks the title and the text first, showing the text's problem where it is written", async () => {
    const props = renderComposer();
    choose("Preview");
    expect(screen.getByText("Nothing to preview yet.")).toBeTruthy();
    submit("Publish");
    expect(await screen.findByText("Give the post a title of at least 3 characters.")).toBeTruthy();
    expect(screen.getByText("Write the post.")).toBeTruthy();
    expect(screen.getByLabelText("Text")).toBeTruthy();
    expect(props.requests.create).not.toHaveBeenCalled();
  });

  it("previews the text as it will read", () => {
    renderComposer();
    write("Office closed", "The office is **closed** on Friday.");
    choose("Preview");
    const preview = screen.getByTestId("post-preview");
    expect(within(preview).getByText("closed").tagName).toBe("STRONG");
    choose("Write");
    expect((screen.getByLabelText("Text") as HTMLTextAreaElement).value).toBe("The office is **closed** on Friday.");
  });

  it("asks for departments when the post is for some, and sends their ids", async () => {
    const props = renderComposer();
    write("Engineering offsite", "Details inside.");
    choose("Departments");
    const list = screen.getByRole("group", { name: "Departments" });
    expect(within(list).getAllByRole("checkbox").map((box) => box.closest("label")?.textContent)).toEqual(["Engineering", "People"]);
    submit("Publish");
    expect(await screen.findByText("Choose at least one department.")).toBeTruthy();

    fireEvent.click(within(list).getByRole("checkbox", { name: "Engineering" }));
    submit("Publish");
    await waitFor(() => expect(props.onSaved).toHaveBeenCalled());
    expect(props.requests.create).toHaveBeenCalledWith(expect.objectContaining({ audience: "departments", audience_ids: ["d-eng"] }));
  });

  it("schedules it for a time at least a minute away, in the reader's time zone", async () => {
    const props = renderComposer();
    write("Payroll runs early", "On the 24th.");
    choose("Schedule");
    const at = screen.getByLabelText("Date and time");
    expect(document.getElementById(at.getAttribute("aria-describedby") ?? "")?.textContent).toMatch(/^In your time zone \(.+\)\.$/);

    fireEvent.change(at, { target: { value: isoToLocalInput("2026-12-10T10:00:20Z") } });
    submit("Schedule");
    expect(await screen.findByText("Choose a time at least a minute from now.")).toBeTruthy();

    fireEvent.change(at, { target: { value: isoToLocalInput("2026-12-11T04:30:00Z") } });
    submit("Schedule");
    await waitFor(() => expect(props.onSaved).toHaveBeenCalled());
    expect(props.requests.publish).toHaveBeenCalledWith(expect.anything(), { publish_at: "2026-12-11T04:30:00.000Z", pinned: false });
  });

  it("pins only a post that goes out, in the request that publishes it", async () => {
    const props = renderComposer();
    write("Welcome", "Hello.");
    const pin = screen.getByRole("checkbox", { name: "Pin to the top of the feed" });
    choose("Save as draft");
    expect((pin as HTMLInputElement).disabled).toBe(true);
    expect(document.getElementById(pin.getAttribute("aria-describedby") ?? "")?.textContent).toBe("Only a post that is out, or scheduled, can be pinned.");

    choose("Publish now");
    fireEvent.click(pin);
    expect(document.getElementById(pin.getAttribute("aria-describedby") ?? "")?.textContent).toBe("It replaces the post pinned now.");
    submit("Publish");
    await waitFor(() => expect(props.onSaved).toHaveBeenCalled());
    expect(props.requests.publish).toHaveBeenCalledWith(expect.objectContaining({ status: "draft" }), { pinned: true });
    expect(props.requests.update).not.toHaveBeenCalled();
    expect(props.onSaved).toHaveBeenCalledWith(expect.objectContaining({ status: "published", pinned: true }), true);
  });

  it("only creates a draft when asked to", async () => {
    const props = renderComposer();
    write("Notes for later", "Draft text.");
    choose("Save as draft");
    submit("Save draft");
    await waitFor(() => expect(props.onSaved).toHaveBeenCalledWith(expect.objectContaining({ status: "draft" }), true));
    expect(props.requests.publish).not.toHaveBeenCalled();
  });
});

describe("when saving fails part-way", () => {
  it("says the draft is saved, and trying again only publishes it", async () => {
    const requests = fakeRequests();
    requests.publish.mockRejectedValueOnce(new ProblemError({ type: "urn:verve:problem:upstream-unavailable", title: "Unavailable", status: 503, detail: "Try again in a moment." }));
    const props = renderComposer(null, requests);
    write("Office closed on Friday", "Closed.");
    submit("Publish");

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Saved as a draft, but not sent out");
    expect(props.onSaved).not.toHaveBeenCalled();

    submit("Publish");
    await waitFor(() => expect(props.onSaved).toHaveBeenCalledWith(expect.objectContaining({ status: "published" }), true));
    expect(requests.create).toHaveBeenCalledTimes(1);
    expect(requests.publish).toHaveBeenCalledTimes(2);
  });

  it("puts a schedule the API finds in the past on the time", async () => {
    const requests = fakeRequests();
    requests.publish.mockRejectedValueOnce(new ProblemError({ type: "urn:verve:problem:publish-in-past", title: "In the past", status: 422 }));
    renderComposer(null, requests);
    write("Payroll runs early", "On the 24th.");
    choose("Schedule");
    fireEvent.change(screen.getByLabelText("Date and time"), { target: { value: isoToLocalInput("2026-12-11T04:30:00Z") } });
    submit("Schedule");
    expect(await screen.findByText("Choose a time at least a minute from now.")).toBeTruthy();
    expect(screen.getByLabelText("Date and time").getAttribute("aria-invalid")).toBe("true");
  });

  it("asks to choose the departments again when one no longer exists", async () => {
    const requests = fakeRequests();
    requests.create.mockRejectedValue(new ProblemError({ type: "urn:verve:problem:audience-invalid", title: "Unknown audience", status: 422 }));
    renderComposer(null, requests);
    write("Engineering offsite", "Details inside.");
    choose("Departments");
    fireEvent.click(screen.getByRole("checkbox", { name: "People" }));
    submit("Publish");
    expect(await screen.findByText("One of these no longer exists. Reload the page and choose again.")).toBeTruthy();
  });
});

describe("editing a post", () => {
  const published = post("a1", { pinned: false });

  it("keeps priority and audience fixed once it is out, and sends the pin with the other changes", async () => {
    const props = renderComposer(published);
    expect(screen.getByRole("dialog", { name: "Edit post" })).toBeTruthy();
    expect(screen.getByText("The title, the text and the pin can still change; priority and audience are fixed now.")).toBeTruthy();
    expect((screen.getByRole("group", { name: "Priority" }) as HTMLFieldSetElement).disabled).toBe(true);
    expect((screen.getByRole("group", { name: "Who sees it" }) as HTMLFieldSetElement).disabled).toBe(true);
    expect(screen.getByRole("radio", { name: "Important" }).matches(":disabled")).toBe(true);
    expect(screen.queryByRole("group", { name: "When it goes out" })).toBeNull();

    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Office closed on Friday and Saturday" } });
    fireEvent.click(screen.getByRole("checkbox", { name: "Pin to the top of the feed" }));
    submit("Save changes");
    await waitFor(() => expect(props.onSaved).toHaveBeenCalledWith(expect.objectContaining({ pinned: true }), false));
    expect(props.requests.update).toHaveBeenCalledTimes(1);
    expect(props.requests.update).toHaveBeenCalledWith(published, { title: "Office closed on Friday and Saturday", pinned: true });
  });

  it("closes without a request when nothing changed", async () => {
    const props = renderComposer(published);
    submit("Save changes");
    await waitFor(() => expect(props.onClose).toHaveBeenCalled());
    expect(props.requests.update).not.toHaveBeenCalled();
  });

  it("offers to send a scheduled post now or keep it scheduled", () => {
    renderComposer(post("s1", { status: "scheduled", published_at: null, publish_at: "2026-12-11T04:30:00Z" }));
    const when = screen.getByRole("group", { name: "When it goes out" });
    expect(within(when).getAllByRole("radio").map((radio) => radio.closest("label")?.textContent)).toEqual(["Publish now", "Keep scheduled"]);
    expect((screen.getByRole("radio", { name: "Keep scheduled" }) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText("Date and time") as HTMLInputElement).value).toBe(isoToLocalInput("2026-12-11T04:30:00Z"));
  });

  it("says when someone else saved first, and asks the page to reload the post", async () => {
    const requests = fakeRequests();
    requests.update.mockRejectedValue(new ProblemError({ type: "urn:verve:problem:precondition-failed", title: "Stale", status: 412 }));
    const props = renderComposer(published, requests);
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Office closed all week" } });
    submit("Save changes");
    expect((await screen.findByRole("alert")).textContent).toContain("Someone else saved first");
    expect(props.onStale).toHaveBeenCalled();
  });
});
