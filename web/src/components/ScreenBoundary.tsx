import { Component, type ReactNode } from "react";
import { t } from "../i18n";

/**
 * A screen chunk that fails to load (a dropped connection, or a deploy replacing
 * the hashed files under a tab that is still open) used to take the whole root
 * to a blank page. Catch it at the screen level: keep the shell, say what
 * happened, and offer a reload. Keyed by the tab so switching screens retries.
 */
export class ScreenBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch() {
    // The chunk error is already in the console; nothing to add.
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div className="flex h-full min-h-[40vh] flex-col items-center justify-center gap-2.5 px-6 text-center" role="alert">
        <p className="text-[15px] font-medium">{t("This screen could not load.")}</p>
        <p className="max-w-[340px] text-[13px] leading-relaxed text-muted">
          {t("The connection dropped or an update replaced its files. Reload to continue.")}
        </p>
        <button
          type="button"
          onClick={() => window.location.reload()}
          className="mt-1 rounded-full bg-accent px-5 py-2 text-[13.5px] font-medium text-accent-fg"
        >
          {t("Reload")}
        </button>
      </div>
    );
  }
}
