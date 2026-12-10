import { cn } from "@/lib/utils";

import styles from "./number-ticker.module.css";

const DIGITS = ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9"];
const FORMAT = new Intl.NumberFormat("en-IN");

/**
 * A count that rolls up to its value when the page appears (see the CSS
 * module for how). Screen readers get the plain number; the rolling digits
 * are hidden from them. It needs no JavaScript, so it works in server-rendered
 * pages and costs nothing to download.
 */
export function NumberTicker({ value, className }: { value: number; className?: string }) {
  const text = FORMAT.format(value);
  const characters = [...text];
  return (
    <span className={cn(styles.ticker, className)}>
      <span className="sr-only">{text}</span>
      <span aria-hidden className="inline-flex">
        {characters.map((character, index) => {
          // Places count from the right, so the units start first, like a counter.
          const place = characters.length - 1 - index;
          if (!DIGITS.includes(character)) {
            return <span key={index}>{character}</span>;
          }
          return (
            <span key={index} className={styles.column} style={{ "--digit": Number(character), "--place": place }}>
              <span className={styles.sizer}>{character}</span>
              <span className={styles.strip}>
                {DIGITS.map((digit) => (
                  <span key={digit}>{digit}</span>
                ))}
              </span>
            </span>
          );
        })}
      </span>
    </span>
  );
}
