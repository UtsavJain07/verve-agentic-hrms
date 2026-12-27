import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock, type MockInstance } from "vitest";

import CreateTokenControl from "@/components/settings/create-token-control";
import CreateTokenDialog from "@/components/settings/create-token-dialog";
import RevealOnce from "@/components/settings/reveal-once";
import RevokeButton from "@/components/settings/revoke-button";
import type { AccessTokenCreate, CreatedAccessToken } from "@/lib/api/types";
import { ProblemError, type Problem } from "@/lib/problem";
import { getQueryClient } from "@/lib/query-client";

import { EMPLOYEE_SCOPES, accessToken, answer, created, madeUpToken, problem } from "./support";

vi.mock("motion/react", () => import("../../support/motion"));
const api = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn(), DELETE: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));
const router = vi.hoisted(() => ({ refresh: vi.fn(), replace: vi.fn(), push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));
const signIn = vi.hoisted(() => ({ redirect: vi.fn() }));
vi.mock("@/lib/auth/sign-in-redirect", () => ({ redirectToSignIn: signIn.redirect, signInUrl: (path: string) => `/login?next=${encodeURIComponent(path)}` }));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

let writeText: Mock<(text: string) => Promise<void>>;

beforeEach(() => {
  api.GET.mockReset();
  api.POST.mockReset();
  api.DELETE.mockReset();
  router.refresh.mockReset();
  signIn.redirect.mockReset();
  toast.success.mockReset();
  writeText = vi.fn(() => Promise.resolve());
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
});

afterEach(() => {
  Reflect.deleteProperty(navigator, "clipboard");
});

function problemError(slug: string, status: number, extra: Partial<Problem> = {}): ProblemError {
  return new ProblemError({ type: `urn:verve:problem:${slug}`, title: slug, status, ...extra });
}

function checkbox(container: HTMLElement, name: string): HTMLInputElement {
  return within(container).getByRole("checkbox", { name }) as HTMLInputElement;
}

describe("creating a token", () => {
  function renderControl(activeCount = 2) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <CreateTokenControl scopes={EMPLOYEE_SCOPES} activeCount={activeCount} />
      </QueryClientProvider>,
    );
    return client;
  }

  it("asks for a name, what it may do and how long it works, with the scopes the role allows", async () => {
    renderControl();
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    const dialog = await screen.findByRole("dialog", { name: "Create a token" });
    const name = within(dialog).getByRole("textbox", { name: "Name" });
    await waitFor(() => expect(document.activeElement).toBe(name));
    expect(name.getAttribute("maxlength")).toBe("60");

    // Making changes needs reading first, both ways.
    const read = checkbox(dialog, "Read HR data");
    const write = checkbox(dialog, "Make HR changes (you confirm each one)");
    fireEvent.click(write);
    expect([read.checked, write.checked]).toEqual([true, true]);
    fireEvent.click(read);
    expect([read.checked, write.checked]).toEqual([false, false]);

    // A scope the role cannot give is there, disabled, with the reason.
    const recruiting = within(dialog).getByRole("checkbox", { name: "Read recruiting data", description: /Not open to your role: it has no tools here\./ }) as HTMLInputElement;
    expect(recruiting.disabled).toBe(true);
    expect(checkbox(dialog, "Ask analytics questions").disabled).toBe(true);

    // Each scope counts its tools and lists them behind a disclosure.
    const hrRead = dialog.querySelector<HTMLElement>('[data-scope="hr.read"]')!;
    expect(hrRead.querySelector("summary")?.textContent).toBe("4 tools");
    expect(within(hrRead).getByRole("list", { name: "Tools of Read HR data", hidden: true }).textContent).toBe("get_personlist_teamget_leave_balancespreview_leave");
    expect(dialog.querySelector('[data-scope="recruiting.read"] summary')).toBeNull();

    expect((within(dialog).getByRole("radio", { name: "30 days" }) as HTMLInputElement).checked).toBe(true);
  });

  it("shows the token once, keeps it out of every cache, store, address and log, and clears it on close", async () => {
    const consoles: MockInstance[] = (["log", "info", "warn", "error", "debug"] as const).map((level) => vi.spyOn(console, level));
    const client = renderControl();
    const token = madeUpToken();
    const record = accessToken("t9", "Laptop", { scopes: ["hr.read", "knowledge.read"] });
    api.POST.mockImplementationOnce(() => Promise.reject(new TypeError("Failed to fetch"))).mockImplementationOnce(() => answer(created(record, token), 201));

    const trigger = screen.getByRole("button", { name: "Create token" });
    fireEvent.click(trigger);
    const dialog = await screen.findByRole("dialog", { name: "Create a token" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Name" }), { target: { value: " Laptop " } });
    fireEvent.click(checkbox(dialog, "Read HR data"));
    fireEvent.click(checkbox(dialog, "Search policies"));
    fireEvent.click(within(dialog).getByRole("radio", { name: "90 days" }));

    // The first attempt's answer is lost; sending again reuses its key, so the API makes one token at most.
    fireEvent.click(within(dialog).getByRole("button", { name: "Create token" }));
    expect((await within(dialog).findByRole("alert")).textContent).toContain("Connection lost.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Create token" }));

    const reveal = await screen.findByTestId("reveal-once");
    expect(api.POST).toHaveBeenCalledTimes(2);
    type Sent = [string, { params: { header: Record<string, string> }; body: AccessTokenCreate }];
    const [first, second] = api.POST.mock.calls as [Sent, Sent];
    expect(first[0]).toBe("/me/tokens");
    expect(first[1].body).toEqual({ name: "Laptop", scopes: ["hr.read", "knowledge.read"], expires_in_days: 90 });
    expect(second[1].params.header["Idempotency-Key"]).toBe(first[1].params.header["Idempotency-Key"]);
    expect(screen.queryByRole("dialog", { name: "Create a token" })).toBeNull();
    expect(router.refresh).toHaveBeenCalledTimes(1);

    // The reveal holds it, in a read-only field that has focus.
    const field = within(reveal).getByTestId("revealed-token") as HTMLInputElement;
    expect(within(reveal).getByRole("heading", { name: "Copy your token for “Laptop”" })).toBeTruthy();
    expect(field.value).toBe(token);
    await waitFor(() => expect(document.activeElement).toBe(field));

    // Nowhere else: not the query or mutation cache (this page's or the app's), storage, the address or the console.
    for (const cache of [client, getQueryClient()]) {
      expect(cache.getQueryCache().getAll()).toHaveLength(0);
      expect(cache.getMutationCache().getAll()).toHaveLength(0);
    }
    for (const storage of [window.localStorage, window.sessionStorage]) {
      const stored = Array.from({ length: storage.length }, (_, index) => storage.getItem(storage.key(index) ?? "") ?? "");
      expect(stored.join("\n")).not.toContain(token);
    }
    expect(window.location.href).not.toContain(token);
    expect(consoles.flatMap((spy) => spy.mock.calls.flat().map(String)).join("\n")).not.toContain(token);

    // Closing asks first, and the text is gone afterwards; focus goes back to the button.
    fireEvent.click(within(reveal).getByRole("button", { name: "Done" }));
    fireEvent.click(await screen.findByRole("button", { name: "Yes, close" }));
    await waitFor(() => expect(screen.queryByTestId("reveal-once")).toBeNull());
    expect(document.body.innerHTML).not.toContain(token);
    await waitFor(() => expect(document.activeElement).toBe(trigger));
  });

  it("waits for a revoke at ten active tokens, and says why", () => {
    renderControl(10);
    const button = screen.getByRole("button", { name: "Create token" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(document.getElementById(button.getAttribute("aria-describedby") ?? "")?.textContent).toBe("You have 10 active tokens. Revoke one to create another.");
  });

  it("goes to sign-in when the session has ended", async () => {
    renderControl();
    api.POST.mockImplementationOnce(() => problem("unauthenticated", 401));
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    const dialog = await screen.findByRole("dialog", { name: "Create a token" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Name" }), { target: { value: "Laptop" } });
    fireEvent.click(checkbox(dialog, "Search policies"));
    fireEvent.click(within(dialog).getByRole("button", { name: "Create token" }));
    await waitFor(() => expect(signIn.redirect).toHaveBeenCalled());
  });
});

describe("the create form's checks and refusals", () => {
  function renderDialog(onCreate: (body: AccessTokenCreate, key: string) => Promise<CreatedAccessToken>) {
    const onCreated = vi.fn();
    render(<CreateTokenDialog scopes={EMPLOYEE_SCOPES} onCreate={onCreate} onCreated={onCreated} onClose={vi.fn()} />);
    const dialog = screen.getByRole("dialog", { name: "Create a token" });
    const name = within(dialog).getByRole("textbox", { name: "Name" });
    const submit = () => fireEvent.click(within(dialog).getByRole("button", { name: "Create token" }));
    return { dialog, name, submit, onCreated };
  }

  it("asks for a name and a scope before sending anything", async () => {
    const onCreate = vi.fn<(body: AccessTokenCreate, key: string) => Promise<CreatedAccessToken>>();
    const { dialog, name, submit } = renderDialog(onCreate);
    submit();
    expect(within(dialog).getByText("Name the token after where you will use it, such as “VS Code”.")).toBeTruthy();
    expect(name.getAttribute("aria-invalid")).toBe("true");
    await waitFor(() => expect(document.activeElement).toBe(name));

    fireEvent.change(name, { target: { value: "Laptop" } });
    submit();
    expect(within(dialog).getByText("Tick at least one thing the token may do.")).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(checkbox(dialog, "Read HR data")));
    expect(onCreate).not.toHaveBeenCalled();
  });

  it("uses a new key once the form changes, and the first one again when it changes back", async () => {
    const onCreate = vi.fn<(body: AccessTokenCreate, key: string) => Promise<CreatedAccessToken>>(() => Promise.reject(problemError("internal", 500)));
    const { dialog, name, submit } = renderDialog(onCreate);
    fireEvent.change(name, { target: { value: "Laptop" } });
    fireEvent.click(checkbox(dialog, "Read HR data"));
    submit();
    await waitFor(() => expect(onCreate).toHaveBeenCalledTimes(1));
    await within(dialog).findByRole("alert");
    fireEvent.change(name, { target: { value: "Laptop 2" } });
    submit();
    await waitFor(() => expect(onCreate).toHaveBeenCalledTimes(2));
    fireEvent.change(name, { target: { value: "Laptop" } });
    submit();
    await waitFor(() => expect(onCreate).toHaveBeenCalledTimes(3));
    const keys = onCreate.mock.calls.map(([, key]) => key);
    expect(keys[1]).not.toBe(keys[0]);
    expect(keys[2]).toBe(keys[0]);
  });

  it("puts a clash with another token's name on the name field, until the name changes", async () => {
    const { dialog, name, submit } = renderDialog(() => Promise.reject(problemError("token-name-taken", 409)));
    fireEvent.change(name, { target: { value: "Laptop" } });
    fireEvent.click(checkbox(dialog, "Search policies"));
    submit();
    expect(await within(dialog).findByText("You already have a token with that name. Pick another name, or revoke the old token first.")).toBeTruthy();
    expect(name.getAttribute("aria-invalid")).toBe("true");
    expect(within(dialog).queryByRole("alert")).toBeNull();
    fireEvent.change(name, { target: { value: "Laptop 2" } });
    expect(name.getAttribute("aria-invalid")).toBeNull();
  });

  it("says above the buttons when the limit is reached or a scope is closed to the role", async () => {
    const onCreate = vi
      .fn<(body: AccessTokenCreate, key: string) => Promise<CreatedAccessToken>>()
      .mockRejectedValueOnce(problemError("token-limit", 409))
      .mockRejectedValueOnce(problemError("scope-not-available", 403));
    const { dialog, name, submit } = renderDialog(onCreate);
    fireEvent.change(name, { target: { value: "Laptop" } });
    fireEvent.click(checkbox(dialog, "Search policies"));
    submit();
    expect((await within(dialog).findByRole("alert")).textContent).toBe("You have 10 active tokens. Revoke one you no longer use before creating another.");
    submit();
    await waitFor(() => expect(within(dialog).getByRole("alert").textContent).toBe("That scope is not open to your role. Untick it: your role has no tools it would open."));
  });

  it("shows the API's field errors on their fields", async () => {
    const invalid = problemError("validation-failed", 422, { errors: [{ pointer: "/body/scopes", detail: "Choose scopes from the list." }] });
    const { dialog, name, submit } = renderDialog(() => Promise.reject(invalid));
    fireEvent.change(name, { target: { value: "Laptop" } });
    fireEvent.click(checkbox(dialog, "Search policies"));
    submit();
    expect(await within(dialog).findByText("Choose scopes from the list.")).toBeTruthy();
    fireEvent.click(checkbox(dialog, "Read HR data"));
    expect(within(dialog).queryByText("Choose scopes from the list.")).toBeNull();
  });
});

describe("the one-time reveal", () => {
  function renderReveal(text: string | null) {
    const onKept = vi.fn();
    const onClose = vi.fn();
    render(<RevealOnce record={accessToken("t9", "Laptop")} text={text} onKept={onKept} onClose={onClose} />);
    return { onKept, onClose, reveal: screen.getByTestId("reveal-once") };
  }

  it("focuses a read-only field with the token, and tells the parent it holds the text", async () => {
    const token = madeUpToken();
    const { onKept, reveal } = renderReveal(token);
    const field = within(reveal).getByRole("textbox", { name: "Your new token" }) as HTMLInputElement;
    expect(field.readOnly).toBe(true);
    expect(field.getAttribute("autocomplete")).toBe("off");
    expect(field.getAttribute("spellcheck")).toBe("false");
    expect(field.value).toBe(token);
    await waitFor(() => expect(document.activeElement).toBe(field));
    expect(onKept).toHaveBeenCalledTimes(1);
    expect(reveal.textContent).toContain("Verve will not show this token again.");
    expect(reveal.textContent).toContain("2 scopes. Expires 23 Jan 2027.");
  });

  it("copies the token and announces it", async () => {
    const token = madeUpToken();
    const { reveal } = renderReveal(token);
    fireEvent.click(within(reveal).getByRole("button", { name: "Copy the token" }));
    await waitFor(() => expect(within(reveal).getByRole("status").textContent).toBe("Copied"));
    expect(writeText).toHaveBeenCalledWith(token);
    expect(within(reveal).getByRole("status").getAttribute("aria-live")).toBe("polite");
    expect(within(reveal).getByRole("button", { name: "Copied the token" })).toBeTruthy();
  });

  it("says how to copy by hand when the browser refuses, with the text selected", async () => {
    writeText.mockImplementation(() => Promise.reject(new DOMException("Denied", "NotAllowedError")));
    const { reveal } = renderReveal(madeUpToken());
    const field = within(reveal).getByTestId("revealed-token");
    (within(reveal).getByRole("button", { name: "Copy the token" }) as HTMLButtonElement).focus();
    fireEvent.click(within(reveal).getByRole("button", { name: "Copy the token" }));
    await waitFor(() => expect(within(reveal).getByRole("status").textContent).toContain("select the text and copy it yourself"));
    expect(document.activeElement).toBe(field);
  });

  it("asks before closing, on Escape and on Done, and closes only when told yes", async () => {
    const { onClose, reveal } = renderReveal(madeUpToken());
    fireEvent.keyDown(within(reveal).getByTestId("revealed-token"), { key: "Escape" });
    expect(await screen.findByRole("alertdialog", { name: "Have you copied it?" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Not yet" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(screen.getByTestId("reveal-once")).toBeTruthy();
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.click(within(reveal).getByRole("button", { name: "Done" }));
    fireEvent.click(await screen.findByRole("button", { name: "Yes, close" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("closes at once when a replayed answer brought no text, and says what to do", () => {
    const { onClose, reveal } = renderReveal(null);
    expect(within(reveal).queryByTestId("revealed-token")).toBeNull();
    expect(within(reveal).getByRole("heading", { name: "“Laptop” is created" })).toBeTruthy();
    expect(within(reveal).getByTestId("reveal-missing").textContent).toBe("If you did not copy it then, revoke “Laptop” and create another.");
    fireEvent.click(within(reveal).getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("revoking a token", () => {
  // A revoked button sends focus to the heading one frame after it leaves, and the test before may
  // have left such a frame pending (its unmount happens at cleanup). Let every pending frame run
  // first, while no heading is on the page, so no test sees another test's focus move.
  beforeEach(async () => {
    await new Promise((resolve) => requestAnimationFrame(resolve));
  });

  function openConfirm() {
    render(<RevokeButton tokenId="t1" name="Laptop" />);
    fireEvent.click(screen.getByRole("button", { name: "Revoke Laptop" }));
    return screen.getByRole("alertdialog", { name: "Revoke “Laptop”?" });
  }

  it("asks, naming the token, then revokes it and reads the list again", async () => {
    api.DELETE.mockImplementation(() => answer(undefined, 204));
    const confirm = openConfirm();
    fireEvent.click(within(confirm).getByRole("button", { name: "Revoke token" }));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("“Laptop” is revoked. Clients using it can no longer connect."));
    expect(api.DELETE).toHaveBeenCalledWith("/me/tokens/{token_id}", { params: { path: { token_id: "t1" } } });
    expect(router.refresh).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  });

  it("sends focus to the list's heading once the revoked row leaves with its button", async () => {
    api.DELETE.mockImplementation(() => answer(undefined, 204));
    const { rerender } = render(
      <>
        <h2 id="tokens-heading" tabIndex={-1}>
          Access tokens
        </h2>
        <RevokeButton tokenId="t1" name="Laptop" />
      </>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Revoke Laptop" }));
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Revoke token" }));
    await waitFor(() => expect(router.refresh).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    // The list read again: the row, and the button in it, are gone.
    rerender(
      <h2 id="tokens-heading" tabIndex={-1}>
        Access tokens
      </h2>,
    );
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Access tokens" })));
  });

  it("leaves focus alone when its row leaves without a revoke", async () => {
    const { rerender } = render(
      <>
        <h2 id="tokens-heading" tabIndex={-1}>
          Access tokens
        </h2>
        <RevokeButton tokenId="t1" name="Laptop" />
      </>,
    );
    rerender(
      <h2 id="tokens-heading" tabIndex={-1}>
        Access tokens
      </h2>,
    );
    await new Promise((resolve) => requestAnimationFrame(resolve));
    expect(document.activeElement).toBe(document.body);
  });

  it("treats a token that is already gone as revoked", async () => {
    api.DELETE.mockImplementation(() => problem("not-found", 404));
    fireEvent.click(within(openConfirm()).getByRole("button", { name: "Revoke token" }));
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    expect(router.refresh).toHaveBeenCalledTimes(1);
  });

  it("keeps the question open with the reason when the API refuses", async () => {
    api.DELETE.mockImplementation(() => problem("internal", 500, "The database did not answer."));
    const confirm = openConfirm();
    fireEvent.click(within(confirm).getByRole("button", { name: "Revoke token" }));
    expect((await within(confirm).findByRole("alert")).textContent).toContain("The database did not answer.");
    expect(toast.success).not.toHaveBeenCalled();
    expect(router.refresh).not.toHaveBeenCalled();
    fireEvent.click(within(confirm).getByRole("button", { name: "Keep it" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  });

  it("goes to sign-in when the session has ended", async () => {
    api.DELETE.mockImplementation(() => problem("unauthenticated", 401));
    fireEvent.click(within(openConfirm()).getByRole("button", { name: "Revoke token" }));
    await waitFor(() => expect(signIn.redirect).toHaveBeenCalled());
    expect(toast.success).not.toHaveBeenCalled();
  });
});
