# ADR 016: Uploaded files are checked by content, kept in PostgreSQL and parsed in a separate process

- Status: accepted
- Date: 2026-12-12

## Context
From v0.5 Verve accepts files from outside. HR attaches a candidate's resume, and anyone on the
internet can attach one to an application on the public careers page. Later releases add more
kinds of documents. An upload is a classic way in:
- a name that lies about the type;
- an HTML page served back from the application's own origin;
- a document that expands to gigabytes;
- a parser bug reached through crafted bytes.

A resume also holds personal data, so who can read it matters as much as what it contains.

Verve runs on free tiers with one PostgreSQL database as the system of record (ADR 002). The
files are small (resumes up to 5 MiB) and, for one company, few.

## Decision
- **The bytes decide the type**, never the name or the client's `Content-Type` (`files/sniff.py`).
  - A PDF needs its header at the start and its end-of-file marker near the end.
  - A DOCX must be a ZIP that opens, within limits on its entries, their declared size and their
    compression ratio, and must have:
    - no encrypted entry and no macros (no `vbaProject.bin`, no macro-enabled content type);
    - a `[Content_Types].xml` that declares a Word document, parsed with document type and
      entity declarations refused.
  - Anything else is refused with 415 and the list of accepted types; an empty file gets 422.
  - The stored name is cleaned and given the extension of the detected type.
- **Sizes are limited at three layers.**
  - The web proxy and the API refuse a request body over 6 MiB before parsing it (413
    `payload-too-large`).
  - The upload check reads at most the route's limit plus one byte (resumes: 5 MiB, 413
    `file-too-large`).
  - A `CHECK` constraint caps any stored file at 10 MiB.
- **Files live in PostgreSQL**, in a `files` table: the bytes, their SHA-256, the type and the
  size, stored out of line and uncompressed (PDF and DOCX are compressed already).
  - Identical bytes are stored once (the hash is unique).
  - Under row-level security only the `system` context can read or write the table. Code reaches it
    through one `Storage` interface, and only after checking access to the owning record (a
    resume) in the caller's own context, so no person can read a file directly.
  - A nightly job deletes files older than a day that nothing points to.
- **Downloads are attachments.** Every download carries:
  - `Content-Disposition: attachment` with an RFC 6266 filename;
  - the detected type and `X-Content-Type-Options: nosniff`;
  - `Content-Security-Policy: default-src 'none'; sandbox` and `Cache-Control: private, no-store`.

  Nothing uploaded ever renders as a page of Verve's origin.
- **Text is extracted in a child process with limits**, by a background job, never inside a
  request or an open database transaction.
  - The job runs `python -I -m verve.modules.files.extract_child`, with the bytes on stdin, one
    JSON object back on stdout and a minimal environment.
  - The process gets a 10-second wall clock (its process group is killed), a CPU limit, and on
    Linux a memory limit.
  - PDF text comes from pdfium (`pypdfium2`), DOCX text from the standard library's ZIP and XML
    parsers, with document type and entity declarations refused.
  - At most 20 pages and 50,000 characters are kept, marked as truncated.
- **A bad file is a result, not a failure.** The outcome is recorded on the resume and the worker
  takes the next job:
  - `encrypted`;
  - `unreadable`, which includes a crash of the child;
  - `empty`, such as an image-only PDF;
  - `timed_out`.

  Only database or broker errors are retried. Logs carry the status and the counts, never the text.

## Consequences
- A crafted file reaches only a short-lived process that holds no secrets and no database
  connection, and that is killed at its limits. The API and the worker carry on.
- The database grows with the files. For one company's resumes, deduplicated and under 5 MiB each,
  that is well within a free tier. A deployment with many large files would add an object-store
  implementation of `Storage` and keep the hashes and the access rules in PostgreSQL.
- Files are backed up with the rest of the database, and row-level security guards them like
  every other table.
- Test fixtures are built in code, so the repository carries no binary test files. They include
  PDFs and DOCX files, a ZIP bomb, an encrypted PDF, and HTML and executable headers.
- PNG, JPEG, Markdown and plain text are recognised already, but no route accepts them yet; a later
  route opts in to the types it needs.
- Image-only PDFs yield no text. Optical character recognition would need a model or a paid
  service, so it is left out.

## Alternatives considered
- **Trust the extension or the browser's `Content-Type`**: whoever uploads chooses both.
- **libmagic (`python-magic`) for detection**: a native library in both images, and a guess from
  the first bytes. The accepted types need structural checks anyway: a ZIP is not a DOCX, and a
  DOCX with macros is not one Verve accepts.
- **An object store**: one more service with its own credentials, and a second place where
  personal data lives, outside row-level security. At this scale PostgreSQL holds the files
  easily, and the `Storage` interface leaves room for a store later.
- **Parse in the worker or in the request**: a parser crash, hang or runaway allocation would take
  the worker down, or keep a user waiting. A separate process can be limited and killed.
- **A hosted document or OCR service**: it costs money or sends personal data to a third party.
