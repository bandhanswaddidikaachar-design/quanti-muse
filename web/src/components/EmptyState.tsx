import type { ReactNode } from "react";
import { cx } from "../util";

/**
 * Muse's calm empty state: a small muted glyph on its soft disc, one title line, one
 * reassurance line and, when the screen has one, a primary pill. Centred on the canvas.
 */
export function EmptyState({
  icon,
  title,
  body,
  action,
  children,
  className,
}: {
  icon: ReactNode;
  title: string;
  body?: string;
  action?: ReactNode;
  children?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cx("flex flex-col items-center px-6 py-9 text-center", className)}>
      <div aria-hidden className="flex h-12 w-12 items-center justify-center rounded-full bg-surface-2 text-muted">
        {icon}
      </div>
      <h3 className="mt-3.5 text-[17px] font-semibold leading-snug text-fg">{title}</h3>
      {body && <p className="mt-1.5 max-w-[280px] text-[13px] leading-snug text-muted">{body}</p>}
      {action && <div className="mt-5">{action}</div>}
      {children && <div className="mt-3">{children}</div>}
    </div>
  );
}
