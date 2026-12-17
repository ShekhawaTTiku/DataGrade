import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";

export type ButtonVariant = "primary" | "secondary" | "link";
interface Props extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  busyLabel?: string;
}

export function BusyLine({ children }: { children?: ReactNode }) {
  return <span data-motion="m10" className="busy-line">{children}</span>;
}

export const Button = forwardRef<HTMLButtonElement, Props>(function Button(
  { variant = "link", type = "button", className = "", busyLabel, disabled, children, ...props }, ref
) {
  return (
    <button ref={ref} type={type} className={`button button-${variant} ${className}`.trim()}
      data-motion="m11" disabled={disabled || !!busyLabel} aria-busy={busyLabel ? true : undefined} {...props}>
      {busyLabel ? <BusyLine>{busyLabel}</BusyLine> : children}
    </button>
  );
});
