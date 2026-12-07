// Which look lab variants are on, per browser, as <html> attributes: `data-look` (colour) and
// `data-agents`. ⌥⇧A steps agent styles.
import { useEffect, useState } from "react";
import { fetchJSON, postJSON } from "./api.js";
import { AGENT_STYLES, LOOKS, agentsById, lookById } from "../looks/index.js";

const KEY = "look";
const AGENTS = "look_agents";
export const LOOK_EVENT = "kestrel:look";

const read = (k) => { try { return localStorage.getItem(k); } catch { return null; } };
const write = (k, v) => { try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch { /* private mode */ } };
const announce = (detail) => window.dispatchEvent(new CustomEvent(LOOK_EVENT, { detail }));

// One attribute per axis; the default leaves its attribute off so baseline CSS applies.
function setAttr(name, id, dflt) {
  const root = document.documentElement;
  if (id === dflt) delete root.dataset[name]; else root.dataset[name] = id;
}

// Themes: colour looks Kestrel made (app/looks.py, theme_set tool): role -> #RRGGBB per scheme, written as CSS on
// the role's token. The server owns `active`; the last answer is kept per browser to paint before the fetch lands.
const THEMES = "look_themes";
const HEX = /^#[0-9A-Fa-f]{6}$/;
const THEME_ID = /^theme-[a-z0-9-]+$/;
const TOKEN = /^--[a-z0-9-]+$/;
const NONE = { themes: [], active: null, roles: {} };
let themeState = NONE;

// Server values are still validated before becoming CSS: a non-hex value or non-token name is dropped.
function themeRules(t, roles) {
  const decls = (scheme) => Object.entries(t[scheme] || {})
    .filter(([role, v]) => TOKEN.test(roles[role] || "") && HEX.test(v))
    .map(([role, v]) => `${roles[role]}:${v};`).join("");
  // :root twice so a theme outranks the base palettes whatever the sheet order; schemes scoped as styles.css does.
  const sel = `:root:root[data-look="${t.id}"]`;
  const [dark, light] = [decls("dark"), decls("light")];
  return [
    dark && `${sel}[data-theme="dark"]{${dark}}`,
    dark && `@media (prefers-color-scheme: dark){${sel}:not([data-theme="light"]){${dark}}}`,
    light && `${sel}[data-theme="light"]{${light}}`,
    light && `@media (prefers-color-scheme: light){${sel}:not([data-theme="dark"]){${light}}}`,
  ].filter(Boolean).join("\n");
}

export function writeThemes(state) {
  const themes = (Array.isArray(state?.themes) ? state.themes : []).filter((t) => THEME_ID.test(t?.id || ""));
  themeState = { themes, roles: state?.roles || {},
                 active: themes.some((t) => t.id === state?.active) ? state.active : null };
  let sheet = document.getElementById("look-themes");
  if (!sheet) {
    sheet = document.createElement("style");
    sheet.id = "look-themes";
    document.head.appendChild(sheet);
  }
  sheet.textContent = themes.map((t) => themeRules(t, themeState.roles)).join("\n");
}

export const lookThemes = () => themeState.themes;
const themeById = (id) => themeState.themes.find((t) => t.id === id);
// A theme reads like a look everywhere a look is named.
export const anyLookById = (id) => {
  const t = themeById(id);
  return t ? { id: t.id, name: t.name, question: t.note || "A theme Kestrel made.", theme: true } : lookById(id);
};

function storeThemes() { write(THEMES, themeState.themes.length ? JSON.stringify(themeState) : null); }

// Before first paint, from what the last fetch said.
function restoreThemes() {
  try { writeThemes(JSON.parse(read(THEMES)) || NONE); } catch { writeThemes(NONE); }
}

// From the server at load and whenever a console turn sets a theme (the "looks" topic, wired in main.jsx).
export async function loadThemes() {
  const r = await fetchJSON("/api/looks/themes").catch(() => null);
  if (!r) return;   // offline or an old server: keep what's painted
  writeThemes(r);
  storeThemes();
  applyLook();
  announce(currentLook());
}

async function sendActive(id) {
  await postJSON("/api/looks/themes/active", { id }, "PUT").catch(() => {});
}

export async function removeTheme(id) {
  await fetchJSON(`/api/looks/themes/${encodeURIComponent(id)}`, { method: "DELETE" }).catch(() => {});
  await loadThemes();
}

export function currentLook() { return themeState.active || lookById(read(KEY) || "baseline").id; }
export function currentAgents() { return agentsById(read(AGENTS) || AGENT_STYLES[0].id).id; }

const STEPPED = {
  agents: { list: AGENT_STYLES, key: AGENTS, current: currentAgents },
};
export function setAxis(axis, id) {
  const { list, key } = STEPPED[axis];
  const v = list.find((x) => x.id === id) || list[0];
  write(key, v.id === list[0].id ? null : v.id);
  applyLook();
  announce(v.id);
}
export function stepAxis(axis, by = 1) {
  const { list, current } = STEPPED[axis];
  const i = list.findIndex((x) => x.id === current());
  setAxis(axis, list[(i + by + list.length) % list.length].id);
}

export function applyLook() {
  if (themeState === NONE) restoreThemes();
  setAttr("look", currentLook(), "baseline");
  delete document.documentElement.dataset.needs;   // retired
  setAttr("agents", currentAgents(), AGENT_STYLES[0].id);
  delete document.documentElement.dataset.lookApple;   // round 1 only; clears a stale attribute
}

export function setLook(id) {
  // A theme goes over the picked built-in look and comes off back to it; picking a built-in takes any theme off.
  const theme = themeById(id);
  if (theme || themeState.active) {
    themeState = { ...themeState, active: theme ? theme.id : null };
    storeThemes();
    sendActive(themeState.active);
  }
  if (!theme) {
    const look = lookById(id);
    write(KEY, look.id === "baseline" ? null : look.id);
  }
  applyLook();
  announce(currentLook());
}

// Re-renders on any change to any axis.
export function useLook() {
  const [, bump] = useState(0);
  useEffect(() => {
    const on = () => bump((n) => n + 1);
    window.addEventListener(LOOK_EVENT, on);
    return () => window.removeEventListener(LOOK_EVENT, on);
  }, []);
  return { look: currentLook(), agents: currentAgents(), themes: lookThemes() };
}

export function installLookKeys() {
  window.addEventListener("keydown", (e) => {
    if (!e.altKey || !e.shiftKey || e.metaKey || e.ctrlKey) return;
    if (e.code === "KeyA") { e.preventDefault(); stepAxis("agents", 1); }
  });
}

export { LOOKS };
