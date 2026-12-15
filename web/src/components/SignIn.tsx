import { ExternalLink, LogIn } from "lucide-react";
import { useT } from "../i18n";
import { primaryBtn } from "./Form";

export function SignIn({
  cta,
}: {
  onSignedIn: () => void | Promise<void>;
  useAsModel?: boolean;
  cta?: string;
  autoFocus?: boolean;
}) {
  const t = useT();
  const label = cta ?? t("Continue with QuantID");
  return (
    <div className="space-y-3">
      <p className="text-[13.5px] leading-relaxed text-muted">
        {t("Sign in with QuantID at id.quantmail.in. Your session stays with your devices and model calls route through https://ai.quantrinity.in/v1.")}
      </p>
      <a href="/auth/quantid/login" className={`${primaryBtn} inline-flex w-full items-center justify-center gap-1.5 py-3`}>
        <LogIn size={15} /> {label}
      </a>
      <a href="https://id.quantmail.in" target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-[12px] text-muted hover:text-fg">
        <ExternalLink size={12} /> {t("Open QuantID")}
      </a>
    </div>
  );
}
