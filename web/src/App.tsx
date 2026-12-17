import { Brain, Download, Globe, LayoutGrid, Lightbulb, Loader2, MessageCircle, MonitorSmartphone, MoreHorizontal, Newspaper, Send, SlidersHorizontal, Smartphone, SquareCheckBig, UserRound, Wand2, WifiOff, KeyRound } from "lucide-react";
import { lazy, Suspense, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, lastHealth } from "./api";
import { BrandMark } from "./components/BrandMark";
import { Sheet } from "./components/Sheet";
import { ScreenBoundary } from "./components/ScreenBoundary";
import { DesktopRemoteHint } from "./components/DesktopRemoteHint";
import { FirstSignInSteps, useFirstSignIn } from "./components/FirstSignInSteps";
import { desktopBridge } from "./desktop";
import { Sidebar } from "./components/Sidebar";
import { ChatScreen } from "./screens/ChatScreen";
import { SignInGate } from "./screens/SignInGate";
import { signInDoorNeeded } from "./gate";
import { useStore, type Tab } from "./store";
import { useT } from "./i18n";
import { cx } from "./util";

// The chat and the feed are what opens first; every other screen arrives as its own chunk
// the first time it is shown, so the first paint does not carry the provider form or the
// coding console.
const AccountScreen = lazy(() => import("./screens/AccountScreen").then((m) => ({ default: m.AccountScreen })));
const FeedScreen = lazy(() => import("./screens/FeedScreen").then((m) => ({ default: m.FeedScreen })));
const QuantyLiveVoice = lazy(() => import("./components/QuantyLiveVoice").then((m) => ({ default: m.QuantyLiveVoice })));
const ChatsDrawer = lazy(() => import("./components/ChatsDrawer").then((m) => ({ default: m.ChatsDrawer })));
const FileViewer = lazy(() => import("./components/FileViewer").then((m) => ({ default: m.FileViewer })));
const AvatarStudioScreen = lazy(() => import("./screens/AvatarStudioScreen").then((m) => ({ default: m.AvatarStudioScreen })));
const ChannelsScreen = lazy(() => import("./screens/ChannelsScreen").then((m) => ({ default: m.ChannelsScreen })));
const CodingScreen = lazy(() => import("./screens/CodingScreen").then((m) => ({ default: m.CodingScreen })));
const ConnectionsScreen = lazy(() => import("./screens/ConnectionsScreen").then((m) => ({ default: m.ConnectionsScreen })));
const DevicesScreen = lazy(() => import("./screens/DevicesScreen").then((m) => ({ default: m.DevicesScreen })));
const GoalsScreen = lazy(() => import("./screens/GoalsScreen").then((m) => ({ default: m.GoalsScreen })));
const IdeasScreen = lazy(() => import("./screens/IdeasScreen").then((m) => ({ default: m.IdeasScreen })));
const LibraryScreen = lazy(() => import("./screens/LibraryScreen").then((m) => ({ default: m.LibraryScreen })));
const MemoryScreen = lazy(() => import("./screens/MemoryScreen").then((m) => ({ default: m.MemoryScreen })));
const Onboarding = lazy(() => import("./screens/Onboarding").then((m) => ({ default: m.Onboarding })));
const SettingsScreen = lazy(() => import("./screens/SettingsScreen").then((m) => ({ default: m.SettingsScreen })));
const SkillsScreen = lazy(() => import("./screens/SkillsScreen").then((m) => ({ default: m.SkillsScreen })));

function Loading() {
  return (
    <div className="flex h-full min-h-[40vh] items-center justify-center text-muted">
      <Loader2 className="animate-spin" size={20} />
    </div>
  );
}

/** The five glyphs: outlined at rest, filled with the button's own ink when selected. The fill is the state. */
const glyph = (active: boolean) => ({ size: 26, strokeWidth: active ? 2 : 1.7, fill: active ? "currentColor" : "none", fillOpacity: active ? 0.18 : 0 });
const TABS: Array<{ id: Tab; label: string; icon: (active: boolean) => ReactNode }> = [
  { id: "chat", label: "Chat", icon: (a) => <MessageCircle {...glyph(a)} /> },
  { id: "feed", label: "Feed", icon: (a) => <Newspaper {...glyph(a)} /> },
  { id: "ideas", label: "Ideas", icon: (a) => <Lightbulb {...glyph(a)} /> },
  { id: "goals", label: "Goals", icon: (a) => <SquareCheckBig {...glyph(a)} /> },
  { id: "library", label: "Library", icon: (a) => <LayoutGrid {...glyph(a)} /> },
];

export default function App() {
  const { state, setTab, openFile } = useStore();
  const account = state.hub?.account;
  const draftScope = JSON.stringify([state.authError, account?.base_url, account?.signed_in, account?.signed_in_at, account?.hint]);
  // Keep unsent text while moving between rooms, within this account and browser tab.
  const composerDrafts = useMemo(() => ({ scope: draftScope, texts: new Map<string, string>() }), [draftScope]);
  const firstSignIn = useFirstSignIn();
  const t = useT();
  const [moreOpen, setMoreOpen] = useState(false);
  const moreLinks: Array<{ id: Tab; label: string; icon: ReactNode }> = [
    { id: "memory", label: t("Memory"), icon: <Brain size={19} /> },
    { id: "skills", label: t("Skills"), icon: <Wand2 size={19} /> },
    { id: "connections", label: t("Connections"), icon: <Globe size={19} /> },
    { id: "channels", label: t("Channels"), icon: <Send size={19} /> },
    { id: "devices", label: t("Devices"), icon: <MonitorSmartphone size={19} /> },
    { id: "you", label: t("Settings"), icon: <SlidersHorizontal size={19} /> },
    { id: "account", label: t("Account"), icon: <UserRound size={19} /> },
  ];
  const onMoreTab = !TABS.some((x) => x.id === state.tab);

  // The document title follows the agent's name.
  useEffect(() => {
    const name = state.profile?.name?.trim();
    document.title = name && name.toLowerCase() !== "quanty" ? `${name} · Quanty` : "Quanty";
  }, [state.profile?.name]);

  // the desktop's quick-chat shortcut: to the chat, with the composer focused
  useEffect(() => {
    const off = desktopBridge()?.onQuickChat?.(() => {
      setTab("chat");
      requestAnimationFrame(() => window.dispatchEvent(new Event("nanomuse:quick-chat")));
    });
    return () => {
      if (typeof off === "function") off();
    };
  }, [setTab]);

  // `#devices` etc. opens a section straight away — the desktop tray menu links here.
  useEffect(() => {
    const jump = () => {
      const tab = window.location.hash.slice(1) as Tab;
      if (tab && TABS.some((x) => x.id === tab)) setTab(tab);
      else if (tab === "devices" || tab === "you" || tab === "memory" || tab === "connections" || tab === "channels" || tab === "skills" || tab === "account" || tab === "coding" || tab === "avatar") setTab(tab);
    };
    jump();
    window.addEventListener("hashchange", jump);
    return () => window.removeEventListener("hashchange", jump);
  }, [setTab]);

  // A freshly created account is owed two short steps (a password, which model
  // answers); they float over whatever comes next — setup or the chat.
  const firstSteps = firstSignIn && state.hub?.account.signed_in ? <FirstSignInSteps /> : null;

  // Lite (inside the showcase's phone): the runtime there is set up by its host, so the
  // first-run setup has nothing to ask; mark it done and go straight to the chat.
  const liteSetup = state.lite && state.settings !== null && !state.settings.onboarded;
  useEffect(() => {
    if (liteSetup) void api.onboarded(true).catch(() => undefined);
  }, [liteSetup]);

  if (state.authError) return <TokenGate />;
  // Nothing has arrived from the runtime yet: say so, instead of an empty chat.
  if (!state.loaded) return <Connecting error={state.error} />;
  // The account comes first when nothing else could answer: this runtime asks for one
  // (cloud.required), none is signed in, no model of one's own is ready, and the person has not
  // stepped past the door for a key of their own. The sign-in stays an invitation under Connections.
  if (signInDoorNeeded(state.hub, state.settings, state.signInSkipped)) {
    return <SignInGate />;
  }
  // First run: the server has not seen setup finish and nothing has been said yet.
  if (!state.lite && state.settings && !state.settings.onboarded && !state.onboardingDismissed && !state.threads.some((t) => t.events > 0)) {
    return (
      <Suspense fallback={<Loading />}>
        <Onboarding />
        {firstSteps}
      </Suspense>
    );
  }

  const pendingApprovals = state.pendingApprovals.length;
  // a plan change waiting for your answer is worth a red badge; the count of goals is not
  const proposals = state.goals.filter((g) => g.proposal && g.status !== "cancelled").length;
  const feedUnseen = state.pendingApprovals.filter((a) => a.ts > state.feedSeenAt).length;

  // One column on the phone; on a wide screen (a full browser) and in the desktop app at any
  // width, a sidebar takes over from the tab bar and the chats sheet — same screens either side.
  return (
    <div className={cx("mx-auto flex h-[100dvh] max-w-[760px] flex-col overflow-x-clip bg-bg sm:border-x sm:border-border", !state.lite && "wide:max-w-none wide:flex-row wide:border-x-0")}>
      {!state.lite && (
        <div className="hidden wide:block wide:h-full">
          <Sidebar />
        </div>
      )}
      <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
        {state.gone && (
          <div className="flex items-center justify-center gap-2 bg-surface-2 text-muted text-[12.5px] py-1">
            <WifiOff size={14} /> {t(state.lite ? "This demo has ended." : "This Quanty instance has stopped. Reload the page once it is running again.")}
          </div>
        )}
        {!state.gone && !state.connected && state.loaded && (
          <div className="flex items-center justify-center gap-2 bg-amber-500/15 text-amber-700 dark:text-amber-300 text-[12.5px] py-1">
            <WifiOff size={14} /> {t("Reconnecting to your Quanty…")}
          </div>
        )}
        {!state.lite && <DesktopRemoteHint />}
        {/* `tabbar-room` keeps the screens, the chat's composer included, above the floating bar;
            a wide window has the sidebar instead and gives the room back. */}
        <main className={cx("tabbar-room mx-auto min-h-0 w-full flex-1 wide:max-w-[900px]", !state.lite && "wide:pb-0")}>
          <ScreenBoundary key={state.tab}>
          <Suspense fallback={<Loading />}>
            {state.tab === "chat" && <ChatScreen key={composerDrafts.scope} drafts={composerDrafts.texts} />}
            {state.tab === "feed" && <FeedScreen />}
            {state.tab === "ideas" && <IdeasScreen />}
            {state.tab === "goals" && <GoalsScreen />}
            {state.tab === "library" && <LibraryScreen />}
            {state.tab === "memory" && <MemoryScreen />}
            {state.tab === "skills" && <SkillsScreen />}
            {state.tab === "connections" && <ConnectionsScreen />}
            {state.tab === "channels" && <ChannelsScreen />}
            {state.tab === "devices" && <DevicesScreen />}
            {state.tab === "you" && <SettingsScreen />}
            {state.tab === "account" && <AccountScreen />}
            {state.tab === "coding" && <CodingScreen />}
            {state.tab === "avatar" && <AvatarStudioScreen />}
          </Suspense>
          </ScreenBoundary>
        </main>
        {/* Muse's detached pill bar: a frosted floating pill with six equal slots — the five
            destinations and More — lifted 12px off the bottom edge. The active tab sits in a
            soft filled pill (white/12 on the OLED black, ink/10 in the light theme); the others
            stay outlined in muted grey. In lite (the phone in the showcase) it shows whatever
            the width; otherwise a wide window has the sidebar instead. The nav itself lets taps
            through to the screen; only the pill takes them. */}
        <nav className={cx("tabbar-float pointer-events-none absolute inset-x-0 z-20 flex justify-center px-3", !state.lite && "wide:hidden")}>
          <ul className="pointer-events-auto flex w-full max-w-[420px] items-center gap-0.5 rounded-full border border-border bg-surface/95 px-2 py-1.5 shadow-lg backdrop-blur-xl">
            {TABS.map((tab) => {
              const active = state.tab === tab.id;
              const badge = tab.id === "chat" ? pendingApprovals : tab.id === "feed" ? feedUnseen : tab.id === "goals" ? proposals : 0;
              return (
                <li key={tab.id} className="min-w-0 flex-1">
                  <button
                    type="button"
                    onClick={() => setTab(tab.id)}
                    aria-label={t(tab.label)}
                    aria-current={active ? "page" : undefined}
                    className={cx("flex h-[46px] w-full items-center justify-center transition-colors", active ? "text-fg dark:text-white" : "text-muted hover:text-fg")}
                  >
                    <span className={cx("relative flex h-[46px] w-full max-w-[60px] items-center justify-center rounded-full transition-colors duration-200", active && "bg-fg/10 dark:bg-white/12")}>
                      {tab.icon(active)}
                      {badge > 0 && (
                        <span className="absolute right-1 top-0.5 flex h-[17px] min-w-[17px] items-center justify-center rounded-full bg-rose-500 px-1 text-[10px] font-bold text-white">
                          {badge}
                        </span>
                      )}
                    </span>
                  </button>
                </li>
              );
            })}
            <li className="min-w-0 flex-1">
              <button
                type="button"
                onClick={() => setMoreOpen(true)}
                aria-label={t("More")}
                aria-haspopup="dialog"
                aria-expanded={moreOpen}
                className={cx("flex h-[46px] w-full items-center justify-center transition-colors", onMoreTab || moreOpen ? "text-fg dark:text-white" : "text-muted hover:text-fg")}
              >
                <span className={cx("relative flex h-[46px] w-full max-w-[60px] items-center justify-center rounded-full transition-colors duration-200", (onMoreTab || moreOpen) && "bg-fg/10 dark:bg-white/12")}>
                  <MoreHorizontal size={25} strokeWidth={onMoreTab || moreOpen ? 2 : 1.7} />
                </span>
              </button>
            </li>
          </ul>
        </nav>
      </div>
      <Suspense fallback={null}><ChatsDrawer /></Suspense>
      <Sheet open={moreOpen} onClose={() => setMoreOpen(false)} title={t("More")}>
        <nav aria-label={t("More")} className="space-y-0.5 pb-2">
          {moreLinks.map((item) => {
            const active = state.tab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  setMoreOpen(false);
                  setTab(item.id);
                }}
                aria-current={active ? "page" : undefined}
                className={cx(
                  "flex w-full items-center gap-3 rounded-2xl px-3 py-3 text-left text-[15px] font-medium transition",
                  active ? "bg-surface-2 text-fg" : "text-fg/90 hover:bg-surface-2",
                )}
              >
                <span className={active ? "text-accent" : "text-muted"}>{item.icon}</span>
                <span className="min-w-0 flex-1 truncate">{item.label}</span>
              </button>
            );
          })}
        </nav>
      </Sheet>
      <Suspense fallback={null}><FileViewer path={state.viewer} onClose={() => openFile(null)} /></Suspense>
      <Suspense fallback={null}><QuantyLiveVoice /></Suspense>
      {firstSteps}
      {state.toast && (
        <div className="pointer-events-none fixed inset-x-0 bottom-[calc(6rem+env(safe-area-inset-bottom))] z-[70] flex justify-center px-4">
          <div role="status" className="rise rounded-2xl bg-fg text-bg px-4 py-2 text-[13.5px] shadow-lg max-w-sm text-center">{state.toast}</div>
        </div>
      )}
    </div>
  );
}

/** The first seconds: the socket is on its way, or the runtime cannot be reached at all. */
function Connecting({ error }: { error: string | null }) {
  const t = useT();
  return (
    <div className="mx-auto flex h-[100dvh] max-w-sm flex-col items-center justify-center px-6 text-center">
      {/* the web's splash: the app's mark, no face (the face is the Muse, who is not here yet) */}
      <BrandMark size={72} />
      <p className="mt-4 text-[22px] font-extrabold leading-none tracking-tight">Quanty</p>
      {error ? (
        <>
          <p className="mt-6 text-[15px] font-medium">{t("Could not reach your Quanty.")}</p>
          <p className="mt-1.5 text-[13px] text-muted">{t(error)}</p>
          <button type="button" onClick={() => window.location.reload()} className="mt-5 min-h-11 rounded-full bg-fg px-5 py-2.5 text-[14px] font-medium text-bg">
            {t("Try again")}
          </button>
        </>
      ) : (
        <p className="mt-6 flex items-center gap-2 text-[14px] text-muted">
          <Loader2 className="animate-spin" size={16} /> {t("Connecting to your Quanty…")}
        </p>
      )}
    </div>
  );
}

function TokenGate() {
  const [value, setValue] = useState("");
  // Seeded from the boot health probe (already fetched by the store): the door
  // paints with its QuantID pill on the first frame — no second request, no
  // layout shift when the pill would otherwise appear a moment later.
  const [quantIdEnabled, setQuantIdEnabled] = useState(() => lastHealth()?.quantid_oidc === true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const t = useT();

  useEffect(() => {
    const known = lastHealth();
    if (known) {
      setQuantIdEnabled(known.quantid_oidc === true);
      return;
    }
    let active = true;
    void (async () => {
      try {
        const data = await api.health();
        if (active && data?.quantid_oidc) setQuantIdEnabled(true);
      } catch {
        // Ignore network errors while checking optional QuantID SSO
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  return (
    <div className="relative mx-auto flex h-[100dvh] max-w-md flex-col items-center justify-center overflow-y-auto px-6 py-10 text-center">
      <div aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-[42vh] bg-[radial-gradient(ellipse_at_top,rgb(139_108_255/0.14),transparent_65%)]" />
      <div className="relative flex w-full flex-col items-center">
      <BrandMark size={96} className="drop-shadow-[0_16px_36px_rgb(139_108_255/0.30)]" />
      <h1 className="mt-5 text-[38px] font-extrabold leading-none tracking-tight">Quanty</h1>
      <p className="mt-2.5 text-[14.5px] text-muted">{t("Your personal AI agent — on every device you own")}</p>
      <p className="mt-5 max-w-[340px] text-[13px] leading-relaxed text-muted">
        {t("This app talks to the Quanty server you run yourself. Scan the QR code printed by")}{" "}
        <code className="rounded bg-surface-2 px-1">quanty serve</code>{t(", or paste the access token below.")}
      </p>
      {quantIdEnabled && (
        <div className="mt-6 w-full">
          <a
            href="/auth/quantid/login"
            className="ember-cta inline-flex min-h-12 w-full items-center justify-center gap-2 rounded-full px-5 py-3 text-[15px] font-semibold transition"
          >
            <KeyRound size={17} />
            {t("Continue with QuantID")}
          </a>
          <p className="mt-2 text-[12.5px] text-muted">{t("Sign in with Passkey or QuantMail SSO")}</p>
          <div className="my-5 flex w-full items-center gap-3 text-[12px] text-muted">
            <span className="h-px flex-1 bg-border" />
            <span>{t("or continue with your server")}</span>
            <span className="h-px flex-1 bg-border" />
          </div>
        </div>
      )}
      <form
        className={cx(
          "flex w-full items-center gap-1.5 rounded-full border border-border bg-surface-2 p-1.5 transition focus-within:border-accent/50 focus-within:ring-2 focus-within:ring-accent/25",
          quantIdEnabled ? "" : "mt-5",
        )}
        onSubmit={async (e) => {
          e.preventDefault();
          const token = value.trim();
          if (!token || busy) return;
          setBusy(true);
          setError(null);
          try {
            // Trade the token once for an HttpOnly session cookie; the browser
            // never keeps the long-lived token. The reload then signs us in.
            const res = await fetch("/api/auth/token", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              credentials: "include",
              body: JSON.stringify({ token }),
            });
            if (!res.ok) {
              setError(t("That token was not accepted. Check it and try again."));
              return;
            }
            // A self-hosted sign-in answers the question the cloud door asks, so
            // mark it skipped (the same marker "Use your own API key instead"
            // writes) and land straight in the app.
            try {
              localStorage.setItem("nanomuse_sign_in_skipped", "1");
              localStorage.setItem("quanti_session_hint", "1");
            } catch {
              /* private mode */
            }
            window.location.reload();
          } catch {
            setError(t("Could not reach the Quanty server. Is it running?"));
          } finally {
            setBusy(false);
          }
        }}
      >
        <input
          value={value}
          onChange={(e) => setValue(e.target.value)}
          aria-label={t("Access token")}
          placeholder={t("Access token")}
          name="access-token"
          type="password"
          autoComplete="off"
          spellCheck={false}
          className="min-h-11 min-w-0 flex-1 bg-transparent px-3.5 text-[15px] outline-none placeholder:text-muted"
        />
        <button type="submit" disabled={busy} className="min-h-11 shrink-0 rounded-full bg-accent px-5 text-[14.5px] font-semibold text-accent-fg transition hover:brightness-105 disabled:opacity-60">
          {t("Connect")}
        </button>
      </form>
      {error && (
        <p role="alert" className="mt-2.5 w-full text-[12.5px] text-red-400">
          {error}
        </p>
      )}

      <div className="mt-10 w-full">
        <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-muted">{t("Get the apps")}</p>
        <div className="mt-3 grid grid-cols-1 gap-2.5 sm:grid-cols-2">
          <a
            href="https://github.com/bandhanswaddidikaachar-design/quanti-muse/releases/latest/download/quanti-debug.apk"
            className="flex items-center gap-3 rounded-[20px] border border-border bg-surface px-3.5 py-3 text-left shadow-[0_2px_16px_-8px_rgba(0,0,0,0.25)] transition hover:border-accent/40"
          >
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-accent-soft text-accent">
              <Smartphone size={18} />
            </span>
            <span className="min-w-0">
              <span className="block truncate text-[13.5px] font-semibold">{t("Android APK")}</span>
              <span className="block truncate text-[11.5px] text-muted">{t("Phones and tablets")}</span>
            </span>
          </a>
          <a
            href="https://github.com/bandhanswaddidikaachar-design/quanti-muse/releases"
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-3 rounded-[20px] border border-border bg-surface px-3.5 py-3 text-left shadow-[0_2px_16px_-8px_rgba(0,0,0,0.25)] transition hover:border-accent/40"
          >
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-accent-soft text-accent">
              <Download size={18} />
            </span>
            <span className="min-w-0">
              <span className="block truncate text-[13.5px] font-semibold">{t("All downloads")}</span>
              <span className="block truncate text-[11.5px] text-muted">{t("Desktop & iOS")}</span>
            </span>
          </a>
        </div>
        <p className="mt-3 text-[11.5px] text-muted">{t("Desktop and iOS builds ship from the same repository.")}</p>
      </div>
      </div>
    </div>
  );
}
