"""Cutting a version's canonical text into passages for search, deterministically.

1. Blocks fall into sections by their headings: a passage's section path is the headings above
   its first block, a heading equal to the policy's title left out. A heading at the same or a
   higher level than the section it ends always starts a new passage, and the passage's header
   names it; a deeper heading stays in the passage's text.
2. Each passage has a contextual header (`headers.contextual_header`). Its body (its span of the
   canonical text) aims at 350 to 400 tokens, and header and body together never exceed 440
   tokens or 4,000 characters of content.
3. A paragraph's sentences (`ai.text.sentences.split_sentences`) are added while they fit. When
   the next one does not, a passage of 350 tokens or more ends, and the next passage of the same
   section starts with its last sentence again (if that sentence has at most 60 tokens), so
   neighbouring passages share it; a shorter passage is filled up with the start of that
   sentence, cut between words, and the next passage goes on from the cut.
4. A list is kept whole when it fits the passage, or a new one; otherwise it is split between
   items. A table is kept whole when header and table fit in 440 tokens; otherwise it is split
   between rows, each part after the first starting with the table's header row again
   (`lead_chars` counts that row and its line break, which are not part of the span), unless
   that row alone has more than 100 tokens. Anything
   longer than a passage on its own is cut, at a sentence's end when it has one, else between
   words.
5. A section's last passage of under 80 tokens joins the one before it when the cap allows.

Token counts are the embedding model's (`ai.text.tokens.count_tokens`); since words never span
whitespace, the count of a span is the sum of its sentences' counts.
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Final

from verve.ai.text.sentences import split_sentences
from verve.ai.text.tokens import count_tokens, truncate_tokens
from verve.modules.knowledge.headers import contextual_header
from verve.modules.knowledge.limits import (
    CHUNK_CAP_TOKENS,
    CHUNK_TARGET_MAX_TOKENS,
    CHUNK_TARGET_MIN_TOKENS,
    CONTENT_MAX_CHARACTERS,
    OVERLAP_MAX_TOKENS,
    TRAILING_MIN_TOKENS,
)
from verve.modules.knowledge.parse import Block, BlockKind, ParsedDocument

HEADER_SEPARATOR: Final = "\n\n"
ROW_SEPARATOR: Final = "\n"
# A table's header row is repeated in each part only if it is this short: a longer one would
# crowd out the rows.
LEAD_MAX_TOKENS: Final = 100


@dataclass(frozen=True, slots=True)
class PlannedChunk:
    """A passage to store: its span of the canonical text, header and counts.

    Attributes:
        ordinal: Its place in the version, from 0.
        section_path: The headings above it, outermost first.
        page: The page its first block starts on, for PDF files.
        char_start: Where its body starts in the canonical text.
        char_end: Where its body ends (exclusive).
        lead_chars: How many characters at the start of `content` repeat a table's header row.
        header: Its contextual header.
        content: The repeated header row, if any, then `text[char_start:char_end]`.
        token_count: Tokens of `header`, a blank line and `content` together.
    """

    ordinal: int
    section_path: tuple[str, ...]
    page: int | None
    char_start: int
    char_end: int
    lead_chars: int
    header: str
    content: str
    token_count: int

    @property
    def embedding_text(self) -> str:
        """The text embedded for search: the header, a blank line, the content."""
        return f"{self.header}{HEADER_SEPARATOR}{self.content}"


@dataclass(frozen=True, slots=True)
class _Placed:
    """A block with the section path above it (a heading's path ends with the heading)."""

    block: Block
    path: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Unit:
    """A span the passages are made of: a sentence, a list item, a table row or a heading.

    Attributes:
        start: Its first character in the canonical text.
        end: The character after its last.
        tokens: Its token count.
        sentence: Whether it is a whole sentence of a paragraph, which may start the next
            passage again as overlap.
        path: The section path of its block.
        page: The page of its block.
    """

    start: int
    end: int
    tokens: int
    sentence: bool
    path: tuple[str, ...]
    page: int | None


@dataclass(slots=True)
class _Draft:
    """A passage being filled."""

    path: tuple[str, ...]
    page: int | None
    start: int
    end: int
    lead: str = ""
    lead_tokens: int = 0
    tokens: int = 0
    last: _Unit | None = None
    cut: bool = False


@dataclass(slots=True)
class _Segment:
    """The blocks between two headings that start new passages."""

    blocks: list[_Placed] = field(default_factory=list)


def chunk_document(
    parsed: ParsedDocument, *, title: str, number: int, effective_from: date
) -> list[PlannedChunk]:
    """Return the passages of a parsed version, in order; see the module's description.

    Args:
        parsed: The parsed version; nothing comes of one without text.
        title: The policy's title as of the version.
        number: The version's number.
        effective_from: The day the version takes effect.

    Returns:
        The passages: at least one for any text with a visible character.
    """
    if parsed.text is None or not parsed.blocks:
        return []
    planner = _Planner(parsed.text, title=title, number=number, effective_from=effective_from)
    drafts = planner.plan(_segments(parsed.text, parsed.blocks, title))
    if not drafts:
        # Only headings: then they are the text.
        drafts = planner.plan([_Segment([_Placed(block, ()) for block in parsed.blocks])])
    return [planner.finish(ordinal, draft) for ordinal, draft in enumerate(drafts)]


def _segments(text: str, blocks: Sequence[Block], title: str) -> list[_Segment]:
    """Return the blocks in segments, each block with its section path."""
    title_key = _key(title)
    stack: list[tuple[int, str]] = []
    segments: list[_Segment] = []
    for block in blocks:
        if block.kind is not BlockKind.HEADING:
            if not segments:
                segments.append(_Segment())
            segments[-1].blocks.append(_Placed(block, tuple(name for _, name in stack)))
            continue
        heading = text[block.start : block.end]
        if _key(heading) == title_key:
            continue
        starts_passage = not stack or block.level <= stack[-1][0]
        while stack and stack[-1][0] >= block.level:
            stack.pop()
        stack.append((block.level, heading))
        if starts_passage or not segments:
            segments.append(_Segment())
        else:
            segments[-1].blocks.append(_Placed(block, tuple(name for _, name in stack)))
    return segments


def _key(text: str) -> str:
    return " ".join(text.split()).casefold()


class _Planner:
    """Packs a version's units into passages."""

    def __init__(self, text: str, *, title: str, number: int, effective_from: date) -> None:
        self._text = text
        self._title = title
        self._number = number
        self._effective_from = effective_from
        self._headers: dict[tuple[str, ...], tuple[str, int]] = {}
        self._drafts: list[_Draft] = []
        self._open: _Draft | None = None

    def plan(self, segments: Sequence[_Segment]) -> list[_Draft]:
        """Return the passages of the segments, a passage never spanning two segments."""
        self._drafts = []
        for segment in segments:
            first = len(self._drafts)
            for run in _runs(segment.blocks):
                self._run(run)
            self._close()
            self._merge_trailing(first)
        return self._drafts

    def finish(self, ordinal: int, draft: _Draft) -> PlannedChunk:
        """Return a planned passage with its header and exact token count."""
        header, header_tokens = self._header(draft.path)
        room = CHUNK_CAP_TOKENS - header_tokens - draft.lead_tokens
        end = draft.end
        body = self._text[draft.start : end]
        if count_tokens(body) > room:
            # Counts add up across whitespace, so this only guards against a surprise.
            end = draft.start + max(len(truncate_tokens(body, room).rstrip()), 1)
        content = draft.lead + self._text[draft.start : end]
        return PlannedChunk(
            ordinal=ordinal,
            section_path=draft.path,
            page=draft.page,
            char_start=draft.start,
            char_end=end,
            lead_chars=len(draft.lead),
            header=header,
            content=content,
            token_count=count_tokens(f"{header}{HEADER_SEPARATOR}{content}"),
        )

    # Runs of blocks

    def _run(self, run: Sequence[_Placed]) -> None:
        first = run[0]
        if first.block.kind is BlockKind.LIST_ITEM:
            self._list([self._whole(placed) for placed in run])
        elif first.block.kind is BlockKind.TABLE:
            self._table(first)
        elif first.block.kind is BlockKind.HEADING:
            self._add(self._whole(first))
        else:
            for unit in self._sentences(first):
                self._add(unit)

    def _list(self, items: Sequence[_Unit]) -> None:
        """Add a list whole if it fits this passage or a new one; else item by item."""
        whole = _Unit(
            items[0].start,
            items[-1].end,
            sum(item.tokens for item in items),
            sentence=False,
            path=items[0].path,
            page=items[0].page,
        )
        if self._open is not None and self._fits(self._open, whole):
            self._extend(self._open, whole)
            return
        if self._fits(self._blank(whole), whole):
            self._close()
            self._extend(self._start(whole), whole)
            return
        for item in items:
            self._add(item)

    def _table(self, placed: _Placed) -> None:
        """Add a table whole when it fits in a passage of its own; else row by row."""
        whole = self._whole(placed)
        _, header_tokens = self._header(placed.path)
        fits_cap = (
            header_tokens + whole.tokens <= CHUNK_CAP_TOKENS
            and whole.end - whole.start <= CONTENT_MAX_CHARACTERS
        )
        if fits_cap and self._open is not None and self._fits(self._open, whole):
            self._extend(self._open, whole)
            return
        self._close()
        if fits_cap:
            self._extend(self._start(whole), whole)
            self._close()
            return
        rows = list(self._rows(placed))
        heading_row = self._text[rows[0].start : rows[0].end]
        repeat = rows[0].tokens <= LEAD_MAX_TOKENS
        for row in rows:
            if self._open is not None and self._fits(self._open, row):
                self._extend(self._open, row)
                continue
            self._close()
            draft = self._start(row)
            if repeat and row is not rows[0]:
                draft.lead = heading_row + ROW_SEPARATOR
                draft.lead_tokens = rows[0].tokens
            self._add(row)
        self._close()

    # Adding units

    def _add(self, unit: _Unit) -> None:
        """Add a unit to the open passage, closing passages and cutting the unit as needed."""
        rest: _Unit | None = unit
        while rest is not None:
            draft = self._open or self._start(rest)
            if self._fits(draft, rest):
                self._extend(draft, rest)
                return
            if draft.last is not None and (
                not rest.sentence or draft.tokens >= CHUNK_TARGET_MIN_TOKENS
            ):
                overlap = self._overlap(draft, rest)
                self._close()
                if overlap is not None:
                    self._extend(self._start(overlap), overlap)
                continue
            rest = self._fill(draft, rest)

    def _fill(self, draft: _Draft, unit: _Unit) -> _Unit | None:
        """Add the longest start of `unit` that fits, close the passage; return the rest."""
        room = self._body_max(draft) - draft.tokens
        characters = CONTENT_MAX_CHARACTERS - len(draft.lead) - (unit.start - draft.start)
        end = self._cut(unit, room, characters)
        if end is None:
            if draft.last is not None:
                self._close()
                return unit
            # Not even a piece of a word fits an empty passage: one character always does.
            end = unit.start + 1
        piece = self._unit(unit.start, end, unit, sentence=False)
        self._extend(draft, piece)
        draft.cut = True
        self._close()
        start = end
        while start < unit.end and self._text[start].isspace():
            start += 1
        if start >= unit.end:
            return None
        return self._unit(start, unit.end, unit, sentence=False)

    def _cut(self, unit: _Unit, room: int, characters: int) -> int | None:
        """Return where to cut `unit` so its start fits: at a sentence's end if one fits."""
        if room <= 0 or characters <= 0:
            return None
        span = self._text[unit.start : unit.end]
        piece = truncate_tokens(span[:characters], room).rstrip()
        if not piece:
            return None
        ends = [end for _, end in _sentence_ends(span) if end <= len(piece)]
        return unit.start + (ends[-1] if ends else len(piece))

    def _overlap(self, draft: _Draft, unit: _Unit) -> _Unit | None:
        """Return the sentence the next passage starts with again, if any."""
        last = draft.last
        if (
            last is None
            or draft.cut
            or draft.lead
            or not (unit.sentence and last.sentence)
            or last.tokens > OVERLAP_MAX_TOKENS
            or last.start <= draft.start
        ):
            return None
        return last

    def _fits(self, draft: _Draft, unit: _Unit) -> bool:
        tokens = draft.lead_tokens + draft.tokens + unit.tokens
        characters = len(draft.lead) + unit.end - draft.start
        return tokens <= self._body_max(draft) and characters <= CONTENT_MAX_CHARACTERS

    def _body_max(self, draft: _Draft) -> int:
        _, header_tokens = self._header(draft.path)
        return min(CHUNK_TARGET_MAX_TOKENS, CHUNK_CAP_TOKENS - header_tokens)

    # Passages

    def _blank(self, unit: _Unit) -> _Draft:
        return _Draft(path=unit.path, page=unit.page, start=unit.start, end=unit.start)

    def _start(self, unit: _Unit) -> _Draft:
        self._open = self._blank(unit)
        return self._open

    def _extend(self, draft: _Draft, unit: _Unit) -> None:
        draft.end = unit.end
        draft.tokens += unit.tokens
        draft.last = unit

    def _close(self) -> None:
        if self._open is not None and self._open.last is not None:
            self._drafts.append(self._open)
        self._open = None

    def _merge_trailing(self, first: int) -> None:
        """Join a segment's short last passage to the one before it, if the cap allows."""
        if len(self._drafts) - first < 2:  # noqa: PLR2004 - a last passage and one before it
            return
        previous, last = self._drafts[-2], self._drafts[-1]
        if last.tokens + last.lead_tokens >= TRAILING_MIN_TOKENS or previous.lead or last.lead:
            return
        tokens = count_tokens(self._text[previous.start : last.end])
        _, header_tokens = self._header(previous.path)
        if (
            header_tokens + tokens <= CHUNK_CAP_TOKENS
            and last.end - previous.start <= CONTENT_MAX_CHARACTERS
        ):
            previous.end, previous.tokens, previous.last = last.end, tokens, last.last
            self._drafts.pop()

    # Units

    def _sentences(self, placed: _Placed) -> Iterator[_Unit]:
        block = placed.block
        for start, end in _sentence_ends(self._text[block.start : block.end]):
            yield self._placed_unit(placed, block.start + start, block.start + end, sentence=True)

    def _rows(self, placed: _Placed) -> Iterator[_Unit]:
        block = placed.block
        start = block.start
        for line in self._text[block.start : block.end].split(ROW_SEPARATOR):
            if line.strip():
                yield self._placed_unit(placed, start, start + len(line), sentence=False)
            start += len(line) + len(ROW_SEPARATOR)

    def _whole(self, placed: _Placed) -> _Unit:
        block = placed.block
        return self._placed_unit(placed, block.start, block.end, sentence=False)

    def _placed_unit(self, placed: _Placed, start: int, end: int, *, sentence: bool) -> _Unit:
        tokens = count_tokens(self._text[start:end])
        return _Unit(start, end, tokens, sentence, placed.path, placed.block.page)

    def _unit(self, start: int, end: int, like: _Unit, *, sentence: bool) -> _Unit:
        tokens = count_tokens(self._text[start:end])
        return _Unit(start, end, tokens, sentence, like.path, like.page)

    def _header(self, path: tuple[str, ...]) -> tuple[str, int]:
        if path not in self._headers:
            header = contextual_header(self._title, self._number, self._effective_from, path)
            self._headers[path] = (header, count_tokens(f"{header}{HEADER_SEPARATOR}"))
        return self._headers[path]


def _runs(blocks: Sequence[_Placed]) -> Iterator[list[_Placed]]:
    """Yield the blocks one by one, but consecutive list items together, as one list."""
    run: list[_Placed] = []
    for placed in blocks:
        if placed.block.kind is BlockKind.LIST_ITEM:
            run.append(placed)
            continue
        if run:
            yield run
            run = []
        yield [placed]
    if run:
        yield run


def _sentence_ends(text: str) -> list[tuple[int, int]]:
    return [(span.start, span.end) for span in split_sentences(text)]
