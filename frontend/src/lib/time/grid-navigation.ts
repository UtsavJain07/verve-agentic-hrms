/*
 * Moving the focus around a month laid out Monday to Sunday, as calendar
 * grids do it: arrows move by a day or a week, Home and End go to the start
 * and end of the week, and the focus never leaves the month.
 */

/**
 * The day (counted from 0 for the 1st) that `key` moves the focus to from
 * `day`, or null when the key does not move it. `firstWeekday` is the 1st's
 * column, Monday being 0.
 */
export function moveInMonth(day: number, key: string, daysInMonth: number, firstWeekday: number): number | null {
  const column = (firstWeekday + day) % 7;
  const last = daysInMonth - 1;
  switch (key) {
    case "ArrowRight":
      return Math.min(last, day + 1);
    case "ArrowLeft":
      return Math.max(0, day - 1);
    case "ArrowDown":
      return day + 7 <= last ? day + 7 : day;
    case "ArrowUp":
      return day - 7 >= 0 ? day - 7 : day;
    case "Home":
      return Math.max(0, day - column);
    case "End":
      return Math.min(last, day + (6 - column));
    default:
      return null;
  }
}
