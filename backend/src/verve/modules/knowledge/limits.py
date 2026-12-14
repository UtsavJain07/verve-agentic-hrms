"""How large a policy may be, how much reading it may cost, and how its passages are cut."""

from typing import Final

from verve.ai.text.tokens import CHUNK_TOKEN_CAP, HEADER_TOKEN_CAP
from verve.modules.files.limits import MIB

# The file of a version: PDF, DOCX, Markdown or plain text.
DOCUMENT_MAX_BYTES: Final = 5 * MIB

# Reading a version's text, in a separate process with these limits.
PARSE_MAX_PAGES: Final = 60
PARSE_MAX_CHARACTERS: Final = 300_000
PARSE_WALL_SECONDS: Final = 30.0
PARSE_CPU_SECONDS: Final = 30
# Enforced on Linux only: macOS does not limit a process's address space.
PARSE_ADDRESS_SPACE_BYTES: Final = 512 * MIB
PARSE_OUTPUT_MAX_BYTES: Final = 2 * MIB
# More blocks than this in one document is not a policy but a list of fragments.
PARSE_MAX_BLOCKS: Final = 20_000

# A passage: header and body together within the cap; the body aims at the target.
CHUNK_CAP_TOKENS: Final = CHUNK_TOKEN_CAP
HEADER_CAP_TOKENS: Final = HEADER_TOKEN_CAP
CHUNK_TARGET_MIN_TOKENS: Final = 350
CHUNK_TARGET_MAX_TOKENS: Final = 400
# The next passage of a section starts with the previous one's last sentence, if this short.
OVERLAP_MAX_TOKENS: Final = 60
# A last passage shorter than this joins the one before it when the cap allows.
TRAILING_MIN_TOKENS: Final = 80
# The columns' limits: what a passage's header and content may hold.
HEADER_MAX_CHARACTERS: Final = 600
CONTENT_MAX_CHARACTERS: Final = 4_000

# Embedding passages: per request, and per run of the periodic job.
EMBED_BATCH_SIZE: Final = 32
EMBED_PENDING_MAX: Final = 256

# What a document and a version hold.
TITLE_MIN_LENGTH: Final = 3
TITLE_MAX_LENGTH: Final = 160
DOC_KEY_MIN_LENGTH: Final = 3
DOC_KEY_MAX_LENGTH: Final = 60
CHANGE_NOTE_MAX_LENGTH: Final = 500
INGEST_ERROR_MAX_LENGTH: Final = 300
# An audience names at most this many departments, and as many offices.
MAX_AUDIENCE_PLACES: Final = 20
