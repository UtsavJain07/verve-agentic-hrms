import { z } from "zod";

// The first time Zod parses an object, it checks whether it may compile a faster parser with
// `new Function`. The Content Security Policy (next.config.ts) forbids eval, so that check alone
// logs a policy violation in the browser. Jitless mode never compiles and never checks.
// Import `z` from here, never from "zod" (lint enforces it): a module's imports run before the
// module itself, so the setting is in place before any schema parses.
z.config({ jitless: true });

export { z };
