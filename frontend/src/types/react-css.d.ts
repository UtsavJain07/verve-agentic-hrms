import "react";

declare module "react" {
  /** Allows CSS custom properties such as `--stagger` in `style` objects. */
  interface CSSProperties {
    [property: `--${string}`]: string | number | undefined;
  }
}
