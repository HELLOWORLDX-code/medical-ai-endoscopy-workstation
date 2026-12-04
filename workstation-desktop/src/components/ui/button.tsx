import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "../../lib/utils";

const buttonVariants = cva(
  "inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-workstation border text-sm font-medium transition-workstation focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-action disabled:pointer-events-none disabled:opacity-45",
  {
    variants: {
      variant: {
        default: "border-action bg-action px-3 py-2 text-on-action hover:brightness-110",
        quiet: "border-line bg-panel-float px-3 py-2 text-ink hover:border-line-strong hover:bg-panel-muted",
        ghost: "border-transparent bg-transparent px-2 py-2 text-muted hover:bg-panel-float hover:text-ink",
        danger: "border-critical/60 bg-critical/10 px-3 py-2 text-critical hover:bg-critical/20"
      },
      size: { default: "h-9", icon: "h-8 w-8", compact: "h-7 px-2 text-xs" }
    },
    defaultVariants: { variant: "quiet", size: "default" }
  }
);

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof buttonVariants> {
  asChild?: boolean;
}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "button";
    return <Comp className={cn(buttonVariants({ variant, size, className }))} ref={ref} {...props} />;
  }
);
Button.displayName = "Button";
