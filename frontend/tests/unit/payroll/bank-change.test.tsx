import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import BankChangeDrawer, { type BankChangeDrawerProps } from "@/components/profile/bank-change-drawer";
import { BankChangeTrigger } from "@/components/profile/bank-change-trigger";
import { CompensationHistory } from "@/components/profile/compensation-table";
import type { Compensation } from "@/lib/api/types";
import { accountDigits, accountProblem, bankChangeInput, confirmProblem, maskAccount, reasonProblem } from "@/lib/payroll/bank-change";
import type { BankChangeView } from "@/lib/payroll/views";
import { ProblemError } from "@/lib/problem";

const WAITING: BankChangeView = { id: "bank-1", version: 1, accountMasked: "XXXXXXXX4321", reason: "Moved to a new bank", status: "pending" };

describe("a bank account change", () => {
  it("takes 9 to 18 digits, with spaces or dashes between groups", () => {
    expect(accountDigits(" 1234 5678-9012 ")).toBe("123456789012");
    expect(accountProblem("1234 5678 9012")).toBeNull();
    expect(accountProblem("")).toBe("Enter the new account number.");
    expect(accountProblem("12345678")).toBe("An account number has 9 to 18 digits; this one has 8.");
    expect(accountProblem("1".repeat(19))).toContain("this one has 19");
    expect(accountProblem("12345ABC90")).toBe("Use digits only: an account number has no letters.");
  });

  it("must be typed the same twice", () => {
    expect(confirmProblem("123456789012", "1234 5678 9012")).toBeNull();
    expect(confirmProblem("123456789012", "")).toBe("Type the number again, to be sure of it.");
    expect(confirmProblem("123456789012", "123456789013")).toContain("do not match");
  });

  it("is kept only in its masked form", () => {
    expect(maskAccount("123456789012")).toBe("XXXXXXXX9012");
    expect(maskAccount("1234")).toBeNull();
    expect(maskAccount("12ab5678")).toBeNull();
  });

  it("sends the digits and no empty reason", () => {
    expect(bankChangeInput("1234 5678 9012", "   ")).toEqual({ accountNumber: "123456789012", reason: null });
    expect(bankChangeInput("123456789012", " New salary account ")).toEqual({ accountNumber: "123456789012", reason: "New salary account" });
    expect(reasonProblem("x".repeat(201))).toBe("Keep the reason to 200 characters.");
  });
});

function drawerProps(overrides: Partial<BankChangeDrawerProps> = {}): BankChangeDrawerProps {
  return { currentMasked: "XXXXXXXX1111", onRequest: vi.fn().mockResolvedValue(WAITING), onSent: vi.fn(), onClose: vi.fn(), ...overrides };
}

function typeAccount(first: string, second: string) {
  fireEvent.change(screen.getByLabelText("New account number"), { target: { value: first } });
  fireEvent.change(screen.getByLabelText("The same number again"), { target: { value: second } });
}

describe("BankChangeDrawer", () => {
  it("checks both typings before sending, and previews the masked number", async () => {
    const onRequest = vi.fn().mockResolvedValue(WAITING);
    const onSent = vi.fn();
    render(<BankChangeDrawer {...drawerProps({ onRequest, onSent })} />);
    expect(screen.getByText("XXXXXXXX1111")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Send to HR" }));
    expect(onRequest).not.toHaveBeenCalled();
    expect(screen.getByText("Enter the new account number.")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByLabelText("New account number"));

    typeAccount("1234 5678 9012", "123456789013");
    expect(screen.getByTestId("bank-preview").textContent).toBe("HR will see the new account as XXXXXXXX9012; the full number is not kept.");
    fireEvent.click(screen.getByRole("button", { name: "Send to HR" }));
    expect(onRequest).not.toHaveBeenCalled();
    expect(screen.getByText(/do not match/)).toBeTruthy();

    typeAccount("1234 5678 9012", "123456789012");
    fireEvent.change(screen.getByLabelText("Reason (optional)"), { target: { value: "Salary account moved" } });
    fireEvent.click(screen.getByRole("button", { name: "Send to HR" }));
    expect(onRequest).toHaveBeenCalledWith({ accountNumber: "123456789012", reason: "Salary account moved" });
    await waitFor(() => expect(onSent).toHaveBeenCalledWith(WAITING));
  });

  it("says when there is no account on record", () => {
    render(<BankChangeDrawer {...drawerProps({ currentMasked: null })} />);
    expect(screen.getByText(/There is no bank account on record yet/)).toBeTruthy();
  });

  it("explains a change already waiting, and puts the server's field messages by their fields", async () => {
    const onRequest = vi
      .fn()
      .mockRejectedValueOnce(new ProblemError({ type: "urn:verve:problem:bank-change-pending", title: "Conflict", status: 409 }))
      .mockRejectedValueOnce(
        new ProblemError({
          type: "urn:verve:problem:validation-failed",
          title: "Invalid",
          status: 422,
          errors: [{ pointer: "/body/account_number", detail: "This is not an account number we can pay into." }],
        }),
      );
    const onSent = vi.fn();
    render(<BankChangeDrawer {...drawerProps({ onRequest, onSent })} />);
    typeAccount("123456784321", "123456784321");
    fireEvent.click(screen.getByRole("button", { name: "Send to HR" }));
    expect((await screen.findByRole("alert")).textContent).toContain("A bank change is already waiting");

    fireEvent.click(screen.getByRole("button", { name: "Send to HR" }));
    expect(await screen.findByText("This is not an account number we can pay into.")).toBeTruthy();
    expect(onSent).not.toHaveBeenCalled();
  });
});

describe("BankChangeTrigger", () => {
  it("opens the drawer, sends the request and shows the change as waiting", async () => {
    const onRequest = vi.fn().mockResolvedValue(WAITING);
    render(<BankChangeTrigger currentMasked="XXXXXXXX1111" pending={null} onRequest={onRequest} onCancel={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Change bank account" }));
    await screen.findByLabelText("New account number");
    typeAccount("123456784321", "123456784321");
    fireEvent.click(screen.getByRole("button", { name: "Send to HR" }));
    await waitFor(() => expect(screen.getByTestId("bank-change-pending").textContent).toContain("Change to XXXXXXXX4321 waiting for HR"));
    expect(onRequest).toHaveBeenCalledWith({ accountNumber: "123456784321", reason: null });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("withdraws a waiting change after a confirmation, and offers a new change again", async () => {
    const onCancel = vi.fn().mockResolvedValue(undefined);
    render(<BankChangeTrigger currentMasked="XXXXXXXX1111" pending={WAITING} onRequest={vi.fn()} onCancel={onCancel} />);
    fireEvent.click(screen.getByRole("button", { name: "Withdraw" }));
    fireEvent.click(await screen.findByRole("button", { name: "Withdraw the change" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Change bank account" })).toBeTruthy());
    expect(onCancel).toHaveBeenCalledWith(WAITING);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Change bank account" }));
  });

  it("keeps the change waiting when withdrawing fails, and says why", async () => {
    const onCancel = vi.fn().mockRejectedValue(new ProblemError({ type: "urn:verve:problem:not-found", title: "Not found", status: 404 }));
    render(<BankChangeTrigger currentMasked="XXXXXXXX1111" pending={WAITING} onRequest={vi.fn()} onCancel={onCancel} />);
    fireEvent.click(screen.getByRole("button", { name: "Withdraw" }));
    fireEvent.click(await screen.findByRole("button", { name: "Withdraw the change" }));
    expect((await screen.findByRole("alert")).textContent).toContain("It is no longer there");
    expect(screen.getByTestId("bank-change-pending")).toBeTruthy();
  });
});

describe("the pay table", () => {
  it("names each revision's salary structure, or the company default", () => {
    const revisions = [
      { id: "c2", effective_from: "2026-04-01", annual_ctc: "1440000.00", currency: "INR", reason: "Annual review", structure: { id: "s1", name: "Standard" } },
      { id: "c1", effective_from: "2025-04-01", annual_ctc: "1200000.00", currency: "INR", reason: "Joined", structure: null },
    ] as unknown as Compensation[];
    render(<CompensationHistory revisions={revisions} />);
    expect(screen.getByRole("columnheader", { name: "Structure" })).toBeTruthy();
    expect(screen.getByText("Standard")).toBeTruthy();
    expect(screen.getByText("Company default")).toBeTruthy();
  });
});
