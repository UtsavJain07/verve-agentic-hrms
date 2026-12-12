import { z } from "@/lib/zod";

import type { EmployeePrivate, PrivateSelfUpdate } from "@/lib/api/types";

/*
 * What people may change in their own private record: phone, postal address
 * and emergency contact. Each part is all-or-nothing: an address needs every
 * line but the second, a contact needs a name, a relationship and a phone.
 * Emptying a whole part removes it.
 */

const ADDRESS_FIELDS = ["line1", "line2", "city", "state", "postal_code", "country"] as const;
const EMERGENCY_FIELDS = ["name", "relationship", "phone"] as const;

/** The API's phone check: digits with spaces, brackets or dashes, and an optional leading +. */
const PHONE = /^\+?[0-9][0-9 ()-]{5,22}[0-9]$/;
const PHONE_MESSAGE = "Enter a phone number such as +91 98765 43210.";

const text = (max: number) => z.string().trim().max(max, `Keep this to ${max} characters or fewer.`);
const phone = () => z.string().trim().refine((value) => value === "" || PHONE.test(value), PHONE_MESSAGE);

const isEmpty = (part: Record<string, string>) => Object.values(part).every((value) => value === "");

export const editPrivateSchema = z
  .object({
    phone: phone(),
    address: z.object({
      line1: text(200),
      line2: text(200),
      city: text(100),
      state: text(100),
      postal_code: text(12),
      country: text(100),
    }),
    emergency: z.object({
      name: text(100),
      relationship: text(100),
      phone: phone(),
    }),
  })
  .superRefine(({ address, emergency }, context) => {
    if (!isEmpty(address)) {
      for (const key of ADDRESS_FIELDS) {
        if (key !== "line2" && address[key] === "") {
          context.addIssue({ code: "custom", path: ["address", key], message: "A complete address needs this too." });
        }
      }
      if (address.postal_code !== "" && address.postal_code.length < 3) {
        context.addIssue({ code: "custom", path: ["address", "postal_code"], message: "Enter at least 3 characters." });
      }
    }
    if (!isEmpty(emergency)) {
      for (const key of EMERGENCY_FIELDS) {
        if (emergency[key] === "") {
          context.addIssue({ code: "custom", path: ["emergency", key], message: "An emergency contact needs this too." });
        }
      }
    }
  });

export type PrivateInput = z.input<typeof editPrivateSchema>;
export type PrivateValues = z.output<typeof editPrivateSchema>;

/** The form filled in from the record as it is now. */
export function formForPrivate(record: EmployeePrivate): PrivateInput {
  const { address, emergency } = record;
  return {
    phone: record.phone ?? "",
    address: {
      line1: address?.line1 ?? "",
      line2: address?.line2 ?? "",
      city: address?.city ?? "",
      state: address?.state ?? "",
      postal_code: address?.postal_code ?? "",
      country: address?.country ?? "",
    },
    emergency: {
      name: emergency?.name ?? "",
      relationship: emergency?.relationship ?? "",
      phone: emergency?.phone ?? "",
    },
  };
}

type Address = NonNullable<EmployeePrivate["address"]>;
type Emergency = NonNullable<EmployeePrivate["emergency"]>;

function addressFrom(values: PrivateValues["address"]): Address | null {
  if (isEmpty(values)) {
    return null;
  }
  return { ...values, line2: values.line2 === "" ? null : values.line2 };
}

function emergencyFrom(values: PrivateValues["emergency"]): Emergency | null {
  return isEmpty(values) ? null : values;
}

function sameAddress(first: Address | null, second: Address | null): boolean {
  if (first === null || second === null) {
    return first === second;
  }
  return ADDRESS_FIELDS.every((key) => (first[key] ?? null) === (second[key] ?? null));
}

function sameEmergency(first: Emergency | null, second: Emergency | null): boolean {
  if (first === null || second === null) {
    return first === second;
  }
  return EMERGENCY_FIELDS.every((key) => first[key] === second[key]);
}

/** Only the parts that changed, as the API wants them: null removes a part. */
export function privateChanges(record: EmployeePrivate, values: PrivateValues): PrivateSelfUpdate {
  const change: PrivateSelfUpdate = {};
  const phone = values.phone === "" ? null : values.phone;
  if (phone !== record.phone) {
    change.phone = phone;
  }
  const address = addressFrom(values.address);
  if (!sameAddress(address, record.address)) {
    change.address = address;
  }
  const emergency = emergencyFrom(values.emergency);
  if (!sameEmergency(emergency, record.emergency)) {
    change.emergency = emergency;
  }
  return change;
}

export type PrivateField =
  | "phone"
  | `address.${(typeof ADDRESS_FIELDS)[number]}`
  | `emergency.${(typeof EMERGENCY_FIELDS)[number]}`;

function isOneOf<Option extends string>(options: readonly Option[], value: string | undefined): value is Option {
  return options.some((option) => option === value);
}

/** The form field for an API pointer such as /body/address/city. */
export function privateFieldFor(apiField: string, deeper: string[]): PrivateField | null {
  const [part] = deeper;
  if (apiField === "phone") {
    return "phone";
  }
  if (apiField === "address") {
    // A problem with the address as a whole is shown on its first line.
    return isOneOf(ADDRESS_FIELDS, part) ? `address.${part}` : "address.line1";
  }
  if (apiField === "emergency") {
    return isOneOf(EMERGENCY_FIELDS, part) ? `emergency.${part}` : "emergency.name";
  }
  return null;
}
