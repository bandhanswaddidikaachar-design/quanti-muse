import { ChevronDown, ChevronUp } from "lucide-react";
import type { ReactNode } from "react";
import { cx } from "../util";

/** One settings card: an icon, a title with a status pill, a one-line summary, a body that folds out. */
export function Card({
  icon,
  title,
  summary,
  status,
  open,
  onToggle,
  trailing,
  children,
}: {
  icon: ReactNode;
  title: string;
  summary: string;
  status: { text: string; tone: string };
  open: boolean;
  onToggle?: () => void;
  trailing?: ReactNode;
  children?: ReactNode;
}) {
  const head = (
    <>
      <span className="bg-accent-soft text-accent mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl">{icon}</span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2">
          <span className="text-[15px] font-semibold">{title}</span>
          <span
            className={cx(
              "rounded-full px-2 py-0.5 text-[11px] font-medium",
              status.tone === "ok" &&
                "bg-emerald-500/12 text-emerald-700 dark:text-emerald-300",
              status.tone === "warn" &&
                "bg-amber-500/15 text-amber-700 dark:text-amber-300",
              status.tone === "off" && "bg-surface-2 text-muted",
            )}
          >
            {status.text}
          </span>
        </span>
        <span className="block text-[12.5px] text-muted truncate">
          {summary}
        </span>
      </span>
      {trailing ??
        (onToggle ? (
          open ? (
            <ChevronUp size={18} className="text-muted" />
          ) : (
            <ChevronDown size={18} className="text-muted" />
          )
        ) : null)}
    </>
  );
  return (
    <section className="rounded-[20px] border border-border bg-surface shadow-[0_2px_16px_-10px_rgba(0,0,0,0.18)]">
      {onToggle ? (
        <button
          type="button"
          onClick={onToggle}
          className="flex w-full items-start gap-3 px-4 py-3.5 text-left"
        >
          {head}
        </button>
      ) : (
        <div className="flex w-full items-start gap-3 px-4 py-3.5">{head}</div>
      )}
      {(open || (!onToggle && children)) && children ? (
        <div className="px-4 pb-4 space-y-3">{children}</div>
      ) : null}
    </section>
  );
}

export const inputCls =
  "w-full rounded-[14px] border border-transparent bg-surface-2 px-3.5 py-2.5 text-[14.5px] outline-none placeholder:text-muted focus:border-accent/40 focus:ring-2 focus:ring-accent/25";
export const primaryBtn =
  "flex min-h-[44px] items-center justify-center gap-1.5 rounded-full bg-accent px-4 py-2.5 text-[14px] font-semibold text-accent-fg transition hover:brightness-105 disabled:opacity-40";
export const secondaryBtn =
  "flex min-h-[44px] items-center justify-center gap-1.5 rounded-full border border-border px-4 py-2.5 text-[14px] font-medium text-muted transition hover:bg-surface-2 disabled:opacity-40";

/** A labelled switch with an optional hint under the label. */
export function Toggle({
  label,
  hint,
  checked,
  onChange,
  disabled,
}: {
  label: string;
  hint?: string;
  checked: boolean;
  onChange: (v: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <label className="flex items-start gap-3 cursor-pointer">
      <div className="flex-1">
        <div className="text-[14px]">{label}</div>
        {hint && <div className="text-[12.5px] text-muted leading-snug">{hint}</div>}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className={cx(
          "relative mt-0.5 h-7 w-12 shrink-0 rounded-full transition disabled:opacity-50",
          checked ? "bg-accent" : "bg-surface-2 border border-border",
        )}
      >
        <span className={cx("absolute top-0.5 h-6 w-6 rounded-full bg-white shadow transition", checked ? "left-[22px]" : "left-0.5")} />
      </button>
    </label>
  );
}
