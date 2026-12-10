import { cloneElement, isValidElement, type ComponentProps } from "react";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "@/lib/utils";

/*
 * shadcn/ui's button, restyled for Verve. Hover feedback fades an overlay in
 * (the ::before layer) and lifts the button a pixel, so only opacity and
 * transform ever animate.
 */
const buttonVariants = cva(
  [
    "relative isolate inline-flex shrink-0 cursor-pointer items-center justify-center gap-2 whitespace-nowrap rounded-tile font-medium select-none",
    "transition-transform duration-hover ease-snappy active:translate-y-px motion-reduce:transition-none",
    "before:pointer-events-none before:absolute before:inset-0 before:-z-10 before:rounded-[inherit] before:opacity-0 before:transition-opacity before:duration-hover hover:before:opacity-100",
    "disabled:pointer-events-none disabled:opacity-50",
    "[&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
  ],
  {
    variants: {
      variant: {
        primary:
          "bg-terracotta text-on-accent shadow-glaze focus-glow before:bg-white/15 hover:-translate-y-px motion-reduce:hover:translate-y-0",
        secondary: "border border-grout-strong bg-surface-2 text-fg shadow-glaze before:bg-fg/6",
        ghost: "text-fg-muted hover:text-fg before:bg-fg/6",
        link: "h-auto px-0 text-terracotta underline-offset-4 hover:underline",
      },
      size: {
        sm: "h-8 px-3 text-sm",
        md: "h-10 px-4 text-md",
        lg: "h-12 px-6 text-base",
        icon: "size-9",
      },
    },
    defaultVariants: {
      variant: "primary",
      size: "md",
    },
  },
);

type ButtonProps = ComponentProps<"button"> &
  VariantProps<typeof buttonVariants> & {
    /** Render the child element (for example a Next.js Link) with button styles. */
    asChild?: boolean;
  };

/**
 * The `asChild` pattern in a few lines: the one child element (such as a
 * Next.js Link) is rendered with the button's classes and data attributes
 * merged into its own props. Every page's first load includes the button, so
 * this stays small instead of pulling in a library for it.
 */
function Slot({ children, className, ...props }: ComponentProps<"button">) {
  if (!isValidElement<{ className?: string }>(children)) {
    return null;
  }
  return cloneElement(children, { ...props, className: cn(className, children.props.className) });
}

function Button({ className, variant, size, asChild = false, ...props }: ButtonProps) {
  const Component = asChild ? Slot : "button";
  return (
    <Component
      data-slot="button"
      data-variant={variant ?? "primary"}
      className={cn(buttonVariants({ variant, size }), className)}
      {...props}
    />
  );
}

export { Button, buttonVariants };
