'use client';

/** Counts one view of an episode (when it really starts playing) or an
 * article (when its page opens) on the server.
 *
 * One view per browser and per content every 12 hours: pausing / resuming,
 * replaying or reloading the page doesn't inflate the counter. Best-effort —
 * a network error or blocked storage never disturbs the visitor. */
const WINDOW_MS = 12 * 60 * 60 * 1000;

const ENDPOINTS = {
  episode: (slug: string) => `/api/v1/emissions/episodes/${encodeURIComponent(slug)}/view/`,
  article: (slug: string) => `/api/v1/articles/${encodeURIComponent(slug)}/view/`,
};

const sentThisPage = new Set<string>();

export function trackView(kind: keyof typeof ENDPOINTS, slug: string | undefined | null): void {
  if (!slug || typeof window === 'undefined') return;
  const key = `viewed:${kind}:${slug}`;
  if (sentThisPage.has(key)) return;
  sentThisPage.add(key);
  try {
    const last = Number(window.localStorage.getItem(key) || 0);
    if (Date.now() - last < WINDOW_MS) return;
    window.localStorage.setItem(key, String(Date.now()));
  } catch {
    /* storage blocked: still count once for this page */
  }
  fetch(ENDPOINTS[kind](slug), { method: 'POST', keepalive: true }).catch(() => {});
}
