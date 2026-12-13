"""How large uploads may be, how long their names, and how much reading a document may cost."""

from typing import Final

KIB: Final = 1024
MIB: Final = 1024 * KIB
# No file the platform stores is larger.
PLATFORM_MAX_BYTES: Final = 10 * MIB
RESUME_MAX_BYTES: Final = 5 * MIB
# The request body of a route that takes a file: the file, and room for the form's other fields.
UPLOAD_BODY_LIMIT: Final = 6 * MIB
FILENAME_MAX: Final = 120

# A DOCX is a ZIP container, checked before any part of it is read.
DOCX_MAX_ENTRIES: Final = 1000
DOCX_MAX_UNPACKED_BYTES: Final = 50 * MIB
DOCX_MAX_RATIO: Final = 200
DOCX_MAX_CONTENT_TYPES_BYTES: Final = 64 * KIB

# Reading a document's text, in a separate process.
EXTRACT_MAX_PAGES: Final = 20
EXTRACT_MAX_CHARACTERS: Final = 50_000
EXTRACT_WALL_SECONDS: Final = 10.0
EXTRACT_CPU_SECONDS: Final = 10
# Enforced on Linux only: macOS does not limit a process's address space.
EXTRACT_ADDRESS_SPACE_BYTES: Final = 512 * MIB
EXTRACT_OUTPUT_MAX_BYTES: Final = 256 * KIB
