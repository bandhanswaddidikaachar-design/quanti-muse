import { useEffect, useRef, useState } from "react";
import { dragonClipUrl, dragonUrl, isDragon, studioClipUrl, studioUrl } from "../avatars";
import { useT } from "../i18n";
import { useMood } from "../mood";
import type { Profile, Status } from "../types";
import { cx } from "../util";

/**
 * The agent's face: the dragon (posed by what the agent is doing), a face drawn in the avatar
 * studio or an emoji on a colour. The dragon and a studio face play a short looping clip per
 * mood where there is one — a head shake at rest, headphones and a laptop while working, a
 * crystal ball while waiting, a star when pleased, the same clips the phone plays — and show
 * the still otherwise: small sizes, lists and pickers, a person who prefers reduced motion, a
 * face without clips, a clip that failed to load. Everything else moves as a whole — breathe
 * when idle, sway while working, hop when waiting. Tap it and it wiggles; the dragon is
 * pleased about it.
 */

/** Below this the clip is not worth the bytes: the still shows. */
const CLIP_MIN_PX = 44;
/** Clips that did not load (a studio face without them): the still, and no second request. */
const noClip = new Set<string>();
const reducedMotion = typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export function Avatar({
  profile,
  status,
  size = 40,
  onClick,
  still = false,
  className,
}: {
  profile: Profile | null;
  status?: Status;
  size?: number;
  onClick?: () => void;
  /** no idle animation (lists, pickers) */
  still?: boolean;
  className?: string;
}) {
  const t = useT();
  const [wiggle, setWiggle] = useState(false);
  const [, bump] = useState(0);
  useEffect(() => {
    if (!wiggle) return;
    const id = window.setTimeout(() => setWiggle(false), 900);
    return () => window.clearTimeout(id);
  }, [wiggle]);

  const mood = useMood(status);
  const state = status?.state ?? "idle";
  const color = profile?.color ?? "#FF7A1A";
  // the dragon is the default: no profile yet, or a profile that names it (or a retired face)
  const dragon = !profile || isDragon(profile.avatar);
  // a face from the studio: anything else that is not the emoji
  const studio = !dragon && profile?.avatar ? profile.avatar : null;
  const pose = wiggle ? "happy" : still ? "idle" : mood;
  // the clip for this pose, when one may exist and is wanted here
  const clipCandidate = still || reducedMotion || size < CLIP_MIN_PX ? null : dragon ? dragonClipUrl(pose) : studio ? studioClipUrl(studio, pose) : null;
  const clip = clipCandidate && !noClip.has(clipCandidate) ? clipCandidate : null;
  const motion = wiggle
    ? "avatar-wiggle"
    : still || clip
      ? ""
      : state === "working"
        ? "avatar-working"
        : state === "waiting"
          ? "avatar-waiting"
          : "avatar-idle";
  const stillUrl = dragon ? dragonUrl(pose) : studio ? studioUrl(studio, pose) : "";

  const label = t("{name}'s avatar", { name: profile?.name ?? "Quanty" });

  // The idle clip is decoration: pause it while the tab is hidden so it stops
  // decoding and draining battery in the background, and resume on return.
  const videoRef = useRef<HTMLVideoElement | null>(null);
  useEffect(() => {
    if (typeof document === "undefined") return;
    const apply = () => {
      const v = videoRef.current;
      if (!v) return;
      if (document.hidden) v.pause();
      else if (typeof v.play === "function") void v.play().catch(() => undefined);
    };
    document.addEventListener("visibilitychange", apply);
    apply();
    return () => document.removeEventListener("visibilitychange", apply);
  }, [clip]);

  // The clip is not on the critical path: the still shows first and the video only
  // arms once the browser has been idle a moment (after the composer is up on a
  // phone) — Data-Saver and 2G never load it at all.
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (typeof window === "undefined") return;
    const conn = (navigator as unknown as { connection?: { saveData?: boolean; effectiveType?: string } }).connection;
    if (conn?.saveData || (conn?.effectiveType && /(^|-)2g$/.test(conn.effectiveType))) return;
    const done = () => setArmed(true);
    const ric = (window as unknown as { requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number }).requestIdleCallback;
    if (typeof ric === "function") {
      const id = ric(done, { timeout: 3000 });
      return () => {
        try {
          (window as unknown as { cancelIdleCallback?: (id: number) => void }).cancelIdleCallback?.(id);
        } catch {
          /* ignore */
        }
      };
    }
    const timer = window.setTimeout(done, 2500);
    return () => window.clearTimeout(timer);
  }, []);

  // Off-screen avatars do not decode either: play only while in the viewport.
  useEffect(() => {
    if (!armed || typeof IntersectionObserver === "undefined") return;
    const v = videoRef.current;
    if (!v) return;
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting && !document.hidden) {
            if (typeof v.play === "function") void v.play().catch(() => undefined);
          } else {
            v.pause();
          }
        }
      },
      { threshold: 0.01 },
    );
    io.observe(v);
    return () => io.disconnect();
  }, [armed, clip]);
  const box = cx("relative inline-block shrink-0 select-none rounded-full", className);
  const face = (
    <>
      <span
        className={cx("block h-full w-full overflow-hidden rounded-full will-change-transform", motion)}
        style={dragon || studio ? { background: "#f1efeb" } : { background: `linear-gradient(135deg, ${color}, color-mix(in srgb, ${color} 60%, #ffffff))` }}
      >
        {clip ? (
          armed ? (
            <video
              ref={videoRef}
              key={clip}
              src={clip}
              poster={stillUrl}
              autoPlay
              loop
              muted
              playsInline
              disablePictureInPicture
              onError={() => {
                noClip.add(clip);
                bump((n) => n + 1);
              }}
              className="h-full w-full object-cover"
            />
          ) : (
            <img src={stillUrl} alt="" draggable={false} className="h-full w-full object-cover" />
          )
        ) : dragon || studio ? (
          <img src={stillUrl} alt="" draggable={false} className="h-full w-full object-cover" />
        ) : (
          <span className="flex h-full w-full items-center justify-center leading-none drop-shadow-sm" style={{ fontSize: size * 0.5 }}>
            {profile?.emoji ?? "✨"}
          </span>
        )}
      </span>
      {status && state !== "idle" && (
        <span
          className={cx(
            "absolute -bottom-0.5 -right-0.5 rounded-full border-2 border-bg",
            state === "working" ? "bg-amber-400" : "bg-rose-500",
          )}
          style={{ width: Math.max(10, size * 0.28), height: Math.max(10, size * 0.28) }}
        />
      )}
    </>
  );

  // A button of its own only when it does something; inside another button (the chat header)
  // it is plain markup that still wiggles when tapped.
  if (onClick) {
    return (
      <button
        type="button"
        onClick={() => {
          setWiggle(true);
          onClick();
        }}
        aria-label={label}
        className={cx(box, "transition active:scale-95")}
        style={{ width: size, height: size }}
      >
        {face}
      </button>
    );
  }
  return (
    <span role="img" aria-label={label} onClick={() => setWiggle(true)} className={box} style={{ width: size, height: size }}>
      {face}
    </span>
  );
}
