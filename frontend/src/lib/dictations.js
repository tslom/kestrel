// Dictation history: the last transcripts, kept in this browser only (they're already in the chat or were thrown away).

export const DICT_KEY = "kestrel.dictations";
export const DICT_MAX = 25;

export function readDictations() {
  try {
    const list = JSON.parse(localStorage.getItem(DICT_KEY) || "[]");
    return Array.isArray(list) ? list.filter((d) => d && typeof d.text === "string") : [];
  } catch {
    return [];
  }
}

/** Newest first, a repeat moves to the top instead of doubling; returns the new list. */
export function rememberDictation(text, now = Date.now()) {
  const t = (text || "").trim();
  const list = readDictations();
  if (!t) return list;
  const next = [{ text: t, at: now }, ...list.filter((d) => d.text !== t)].slice(0, DICT_MAX);
  try { localStorage.setItem(DICT_KEY, JSON.stringify(next)); } catch { /* full or blocked: the list still shows */ }
  return next;
}

export function agoShort(at, now = Date.now()) {
  const mins = Math.max(0, Math.floor((now - at) / 60000));
  if (mins < 1) return "now";
  if (mins < 60) return `${mins}m`;
  const hours = Math.round(mins / 60);
  return hours < 48 ? `${hours}h` : `${Math.round(hours / 24)}d`;
}
