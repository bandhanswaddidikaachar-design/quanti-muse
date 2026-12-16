import { cx } from "../util";

/**
 * The app's own mark: an ember-to-rose squircle with a white geometric Q —
 * `public/icon.svg` (the v=3 query busts the old icon out of browser caches).
 * It stands for the app where the app speaks for itself: the sign-in door, the first
 * seconds before the socket is up, the token gate. Never for the Muse: the face is the
 * Muse, the mark is the app.
 */
export function BrandMark({ size = 72, className }: { size?: number; className?: string }) {
  return <img src="/icon.svg?v=4" alt="Quanti" width={size} height={size} draggable={false} className={cx("block shrink-0 select-none", className)} style={{ width: size, height: size }} />;
}
