// The desk's colour tokens, read off `el` (default the root) at call time for what paints outside CSS (the map's canvas,
// the terrain's WebGL scene), so a theme flip lands like everywhere else. No fallbacks: the stylesheet loads before any draw.
export function tok(name, el = document.documentElement) {
  return getComputedStyle(el).getPropertyValue(name).trim();
}

export function palette(el) {
  const t = (name) => tok(name, el);
  return {
    paper: t("--paper"), raise: t("--paper-raise"), ink: t("--paper-ink"), mid: t("--paper-mid"),
    faint: t("--paper-faint"), accent: t("--accent"), data: t("--data"),
    line: t("--paper-line"), line2: t("--paper-line-2"), bad: t("--bad"),
  };
}
