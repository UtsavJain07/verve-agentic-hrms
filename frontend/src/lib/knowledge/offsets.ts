/*
 * The API counts a text's characters as Python does, one per Unicode code
 * point. JavaScript strings count UTF-16 code units, where a character
 * outside the Basic Multilingual Plane (an emoji, say) takes two. Offsets
 * are moved from the first count to the second once, as they arrive, so
 * every slice of the text lands on the characters the API meant.
 */

/** Whether `text` holds a character that takes two UTF-16 code units. */
function hasPairs(text: string): boolean {
  return /[\uD800-\uDBFF][\uDC00-\uDFFF]/.test(text);
}

/**
 * A function from the API's offsets into `text` to string indices. An offset
 * past the end stays past the end by as much, so a check against the text's
 * length still catches it; in a text where every character takes one code
 * unit (nearly every policy), each offset is its own index.
 */
export function codePointIndexer(text: string): (offset: number) => number {
  if (!hasPairs(text)) {
    return (offset) => offset;
  }
  // starts[k] is the string index where the k-th character begins; the last entry is the end.
  const starts: number[] = [];
  for (let index = 0; index < text.length; ) {
    starts.push(index);
    index += (text.codePointAt(index) ?? 0) > 0xffff ? 2 : 1;
  }
  starts.push(text.length);
  const characters = starts.length - 1;
  return (offset) => {
    if (offset < 0) {
      return offset;
    }
    return offset <= characters ? (starts[offset] ?? text.length) : text.length + (offset - characters);
  };
}
