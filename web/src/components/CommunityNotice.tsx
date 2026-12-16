import { Bug, ExternalLink, Github, HeartHandshake } from "lucide-react";
import { useT } from "../i18n";
import { cx } from "../util";
import { markStarred } from "./StarNudge";

export const REPO_URL = "https://github.com/bandhanswaddidikaachar-design/quanti-muse";
export const ISSUES_URL = "https://github.com/bandhanswaddidikaachar-design/quanti-muse/issues/new/choose";
/** The notice on the site, with the whole story: sovereign routing, what is kept, how to help. */
export const NOTICE_URL = "https://id.quantmail.in";

/**
 * The community notice, said plainly wherever the project is introduced: a QuantOS sovereign
 * personal agent, routed through QuantID and Quantrinity `/v1` (Bifrost); what is kept; and
 * the invitation to report bugs, ask for features and send fixes — with the repository one
 * click away. The title opens the same notice at the sovereign identity home.
 */
export function CommunityNotice({ compact = false, className }: { compact?: boolean; className?: string }) {
  const t = useT();
  return (
    <section className={cx("rounded-[22px] border border-accent/25 bg-accent/[0.06] p-4 dark:bg-accent/[0.10]", className)}>
      <a href={NOTICE_URL} target="_blank" rel="noreferrer" className="flex items-start gap-2 text-[13.5px] font-semibold hover:text-accent">
        <HeartHandshake size={16} className="mt-0.5 shrink-0 text-accent" />
        <span className="min-w-0 flex-1 leading-snug">{t("QuantOS Sovereign Personal Agent")}</span>
        <ExternalLink size={12} className="mt-1 shrink-0 text-muted" />
      </a>
      <p className={cx("mt-1.5 leading-relaxed text-fg/85", compact ? "text-[12.5px]" : "text-[13px]")}>
        {t(
          "Quanty is the QuantOS sovereign personal agent: you sign in with QuantID at id.quantmail.in, and every model call routes through Quantrinity /v1 (Bifrost) — your own sovereign inference plane, with no third-party marketplace in the middle. Nothing is sold; what the runtime keeps is yours to see under Settings → Data controls, and the account can be deleted whenever you like.",
        )}
      </p>
      <p className={cx("mt-1.5 leading-relaxed text-fg/85", compact ? "text-[12.5px]" : "text-[13px]")}>
        {t("The people building it use it every day. Report a bug, ask for a feature, send a pull request: that is what moves the project. A star on GitHub helps others find it.")}
      </p>
      <div className="mt-3 flex flex-wrap gap-2 text-[12.5px] font-medium">
        {/* going to GitHub from here counts as the star being done: the asks stop (C1) */}
        <a href={REPO_URL} target="_blank" rel="noreferrer" onClick={markStarred} className="inline-flex items-center gap-1.5 rounded-full bg-fg px-3 py-1.5 text-bg hover:opacity-90">
          <Github size={13} /> {t("Star on GitHub")}
        </a>
        <a href={ISSUES_URL} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 rounded-full border border-border bg-surface px-3 py-1.5 text-fg hover:bg-surface-2">
          <Bug size={13} /> {t("Report a bug or ask for a feature")}
        </a>
      </div>
    </section>
  );
}
