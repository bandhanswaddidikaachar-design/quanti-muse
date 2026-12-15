import { cx } from "../util";

/**
 * The app's own mark: the Quanti Q orb — an obsidian tile with a hairline edge and a
 * luminous orange-to-azure ring — `public/icon.svg`. It stands for the app where the app
 * speaks for itself: the sign-in door, the first seconds before the socket is up, the token
 * gate. Never for the Muse: the face is the Muse, the mark is the app. The obsidian tile
 * stays dark in the light theme too.
 */
export function BrandMark({ size = 72, className }: { size?: number; className?: string }) {
  return <img src="/icon.svg" alt="Quanti" width={size} height={size} draggable={false} className={cx("block shrink-0 select-none", className)} style={{ width: size, height: size }} />;
}
