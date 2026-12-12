import { Fragment, type ReactNode } from "react";

import { cn } from "@/lib/utils";

import { parseBlocks, type Block } from "./blocks";
import { parseInline, type Inline } from "./inline";

/*
 * Verve's Markdown subset as React elements: paragraphs, third- and
 * fourth-level headings, bold, italic, inline code, lists, quotes, and links
 * to https: and mailto: addresses. Everything else is shown as the text that
 * was written. The output is built from React elements only (never
 * dangerouslySetInnerHTML), so text such as "<script>" is always just text:
 * React escapes it like any other string.
 */

function renderInlines(inlines: readonly Inline[]): ReactNode[] {
  return inlines.map((inline, index) => {
    switch (inline.kind) {
      case "text":
        return <Fragment key={index}>{inline.text}</Fragment>;
      case "code":
        return (
          <code key={index} className="rounded-[5px] border border-grout bg-surface-3 px-1 py-px font-mono text-[0.85em]">
            {inline.text}
          </code>
        );
      case "emphasis":
        return <em key={index}>{renderInlines(inline.children)}</em>;
      case "strong":
        return (
          <strong key={index} className="font-semibold">
            {renderInlines(inline.children)}
          </strong>
        );
      case "link":
        return (
          <a key={index} href={inline.href} rel="noopener noreferrer" className="text-terracotta underline underline-offset-2 hover:no-underline">
            {renderInlines(inline.children)}
          </a>
        );
    }
  });
}

/** One block; `tight` list items hold their text directly instead of in a paragraph. */
function renderBlock(block: Block, key: number, tight = false): ReactNode {
  switch (block.kind) {
    case "paragraph":
      return tight ? <Fragment key={key}>{renderInlines(parseInline(block.text))}</Fragment> : <p key={key}>{renderInlines(parseInline(block.text))}</p>;
    case "heading":
      return block.level === 3 ? (
        <h3 key={key} className="pt-1 text-lg text-fg">
          {renderInlines(parseInline(block.text))}
        </h3>
      ) : (
        <h4 key={key} className="pt-1 text-base font-semibold text-fg">
          {renderInlines(parseInline(block.text))}
        </h4>
      );
    case "list": {
      const items = block.items.map((item, index) => (
        <li key={index} className={cn("pl-1", !block.tight && "space-y-2")}>
          {item.map((child, childIndex) => renderBlock(child, childIndex, block.tight))}
        </li>
      ));
      return block.ordered ? (
        <ol key={key} start={block.start === 1 ? undefined : block.start} className="list-decimal space-y-1 pl-5 marker:text-fg-muted">
          {items}
        </ol>
      ) : (
        <ul key={key} className="list-disc space-y-1 pl-5 marker:text-fg-muted">
          {items}
        </ul>
      );
    }
    case "quote":
      return (
        <blockquote key={key} className="space-y-2 border-l-2 border-grout-strong pl-4 text-fg-muted">
          {block.children.map((child, index) => renderBlock(child, index))}
        </blockquote>
      );
  }
}

/** The elements for a Markdown text, ready to place inside a container. */
export function renderMarkdown(source: string): ReactNode[] {
  return parseBlocks(source).map((block, index) => renderBlock(block, index));
}

/** A Markdown text as a block of styled elements; long words and addresses wrap instead of overflowing. */
export function Markdown({ source, className }: { source: string; className?: string }) {
  return <div className={cn("space-y-3 text-md break-words text-fg", className)}>{renderMarkdown(source)}</div>;
}
