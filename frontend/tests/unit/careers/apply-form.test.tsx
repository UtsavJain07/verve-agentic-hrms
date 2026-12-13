import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ApplyForm from "@/components/careers/apply-form";
import { APPLY_PATH, sendApplication } from "@/lib/careers/send-application";

import { filledApplication, JOB_ID, resumeFile } from "../../support/careers";

vi.mock("next/navigation", () => ({ useParams: () => ({ id: "0193a7c2-0000-7000-8000-00000000a001" }) }));

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

function problemAnswer(status: number, slug: string, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify({ type: `urn:verve:problem:${slug}`, title: slug, status, detail: "Refused in a test." }), {
    status,
    headers: { "content-type": "application/problem+json", ...headers },
  });
}

/** The request the form sent, and its multipart body. */
function sentApplication(): { url: string; init: RequestInit; body: FormData } {
  const [url, init] = fetchMock.mock.calls[0] ?? [];
  return { url: String(url), init: init ?? {}, body: init?.body as FormData };
}

function fillIn() {
  fireEvent.change(screen.getByLabelText("First name"), { target: { value: "Tara" } });
  fireEvent.change(screen.getByLabelText("Last name"), { target: { value: "Fernandes" } });
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "tara.fernandes@example.com" } });
  fireEvent.change(screen.getByLabelText("Resume"), { target: { files: [resumeFile("tara-fernandes.pdf")] } });
  fireEvent.click(screen.getByRole("checkbox", { name: /I agree/ }));
}

async function send() {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Send application" }));
  });
}

describe("the application form", () => {
  it("asks for what is missing before sending anything, and starts at the first field", async () => {
    render(<ApplyForm />);
    await send();

    expect(fetchMock).not.toHaveBeenCalled();
    const firstName = screen.getByLabelText("First name");
    expect(document.activeElement).toBe(firstName);
    expect(firstName.getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByText("Enter your first name.")).toBeTruthy();
    expect(screen.getByText("Choose your resume, a PDF or a Word document.")).toBeTruthy();
    expect(screen.getByText("Tick the box to agree, so the application can be kept.")).toBeTruthy();
    // The optional fields have nothing to say.
    expect(screen.getByLabelText("Where you are based (optional)").getAttribute("aria-invalid")).toBeNull();
  });

  it("offers PDF and Word files only, and keeps its honeypot out of sight, reach and autofill", () => {
    render(<ApplyForm />);

    expect(screen.getByLabelText("Resume").getAttribute("accept")).toContain(".pdf,.docx");
    const honeypot = document.querySelector<HTMLInputElement>('input[name="website"]');
    expect(honeypot).not.toBeNull();
    expect(honeypot?.tabIndex).toBe(-1);
    expect(honeypot?.getAttribute("autocomplete")).toBe("off");
    expect(honeypot?.closest('[aria-hidden="true"]')).not.toBeNull();
    // Hidden from assistive technology: no role query finds it.
    expect(screen.queryByRole("textbox", { name: "Website" })).toBeNull();
  });

  it("sends the application through the proxy with the CSRF header, then says it is in", async () => {
    fetchMock.mockResolvedValue(Response.json({ received: true }, { status: 202 }));
    render(<ApplyForm />);
    fillIn();
    await send();

    const { url, init, body } = sentApplication();
    expect(url).toBe("/api/proxy/careers/apply");
    expect(init.method).toBe("POST");
    expect(new Headers(init.headers).get("x-verve-csrf")).toBe("1");
    // The browser writes the multipart content type, boundary and all.
    expect(new Headers(init.headers).get("content-type")).toBeNull();
    expect(body.get("job_id")).toBe(JOB_ID);
    expect(body.get("email")).toBe("tara.fernandes@example.com");
    expect((body.get("resume") as File).name).toBe("tara-fernandes.pdf");
    expect(body.get("consent")).toBe("true");

    const received = screen.getByTestId("application-received");
    expect(within(received).getByRole("heading", { name: "Application received" })).toBe(document.activeElement);
    expect(within(received).getByText("Thank you, Tara. Your application for this job is in.")).toBeTruthy();
    expect(screen.queryByTestId("apply-form")).toBeNull();
  });

  it("shows a sandbox refusal on the email field and keeps everything typed", async () => {
    fetchMock.mockResolvedValue(problemAnswer(422, "sandbox-email"));
    render(<ApplyForm />);
    fillIn();
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "tara@mail.test.invalid" } });
    await send();

    const email = screen.getByLabelText<HTMLInputElement>("Email");
    expect(email.getAttribute("aria-invalid")).toBe("true");
    expect(document.activeElement).toBe(email);
    expect(screen.getByText(/This demo takes made-up addresses only/)).toBeTruthy();
    expect(email.value).toBe("tara@mail.test.invalid");
    expect(screen.getByLabelText<HTMLInputElement>("First name").value).toBe("Tara");
  });

  it("asks kindly to come back later when the form's limit is reached", async () => {
    fetchMock.mockResolvedValue(problemAnswer(429, "rate-limited", { "retry-after": "540" }));
    render(<ApplyForm />);
    fillIn();
    await send();

    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain("Please wait a little.");
    expect(alert.textContent).toContain("Try again in 9 minutes. What you typed is kept.");
    expect(screen.getByRole("button", { name: "Send application" })).toBeTruthy();
  });
});

describe("sendApplication", () => {
  it("reads a refusal's problem and how long to wait", async () => {
    fetchMock.mockResolvedValue(problemAnswer(429, "rate-limited", { "retry-after": "30" }));
    const answer = await sendApplication(JOB_ID, filledApplication());

    expect(fetchMock.mock.calls[0]?.[0]).toBe(APPLY_PATH);
    expect(answer.status).toBe(429);
    expect(answer.problem?.type).toBe("urn:verve:problem:rate-limited");
    expect(answer.retryAfterSeconds).toBe(30);
  });

  it("reports a request that got no answer as status 0, and a refusal without a problem document as such", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    expect(await sendApplication(JOB_ID, filledApplication())).toEqual({ status: 0, problem: null, retryAfterSeconds: null });

    fetchMock.mockResolvedValueOnce(new Response("Bad gateway", { status: 502 }));
    expect(await sendApplication(JOB_ID, filledApplication())).toEqual({ status: 502, problem: null, retryAfterSeconds: null });
  });
});
