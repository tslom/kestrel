// A Playwright-driven page marks every request so the backend refuses its writes and sockets (localguard.is_rig).
// Cleared otherwise: localhost cookies are shared across ports, and the user's own browser must never carry it.
const COOKIE = "kestrel_automation";

document.cookie = navigator.webdriver
  ? `${COOKIE}=1; path=/; SameSite=Strict`
  : `${COOKIE}=; path=/; SameSite=Strict; Max-Age=0`;
