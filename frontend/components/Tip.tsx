// The web tooltip: one short sentence on hover and on keyboard focus.
//
// Wrap a title or a control. A control that can take focus (button, link,
// input) already shows the tip through focus-within; for a plain title pass
// `focusable` so Tab reaches it. The sentence is also the wrapper's
// aria-describedby text, so screen readers read it with the control.
//
// Jon's rule for UI copy: explanatory text is deleted, not explained. Use this
// only for something a person could not work out from the screen.

"use client";

import { useId, type ReactNode } from "react";

export function Tip({
  text,
  children,
  focusable = false,
  className = "",
}: {
  text: string;
  children: ReactNode;
  focusable?: boolean;
  className?: string;
}) {
  const id = useId();
  return (
    <span
      className={`group relative inline-flex items-center ${className}`}
      tabIndex={focusable ? 0 : undefined}
      aria-describedby={id}
    >
      {children}
      <span
        role="tooltip"
        id={id}
        className="pointer-events-none absolute left-0 top-full z-30 mt-1 hidden w-max max-w-xs rounded-md border border-line-strong bg-surface-2 px-3 py-2 text-left text-sm font-normal text-ink shadow-lg group-hover:block group-focus-within:block"
      >
        {text}
      </span>
    </span>
  );
}
