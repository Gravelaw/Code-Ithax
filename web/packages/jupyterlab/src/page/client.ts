/**
 * How the Jupyter page reaches the API (NB-04, ADR-65 addendum 2): through the Jupyter server extension's
 * `/codeithax/api/v1/*` on Jupyter's own origin, signed in by Jupyter's cookie. A write carries Jupyter's
 * XSRF token from its `_xsrf` cookie, as JupyterLab's own requests do; the Code-Ithax token never
 * reaches the page.
 */

/** The base the API client puts `/api/v1/...` after: Jupyter's base URL and `codeithax`. */
export function apiBase(origin: string, jupyterBase: string): string {
  const base = jupyterBase.endsWith("/") ? jupyterBase : `${jupyterBase}/`;
  return `${origin}${base}codeithax`;
}

/** The value of one cookie, or undefined. */
export function cookie(all: string, name: string): string | undefined {
  for (const part of all.split(";")) {
    const at = part.indexOf("=");
    if (at > 0 && part.slice(0, at).trim() === name) return decodeURIComponent(part.slice(at + 1).trim());
  }
  return undefined;
}

/** A `fetch` for the API client: same-origin cookies, and Jupyter's XSRF header on every request that
 * is not a read. */
export function jupyterFetch(
  cookies: () => string,
  send: (r: Request) => Promise<Response> = (r) => fetch(r),
): (input: RequestInfo | URL, init?: RequestInit) => Promise<Response> {
  return (input, init) => {
    const request = new Request(new Request(input, init), { credentials: "same-origin" });
    const xsrf = cookie(cookies(), "_xsrf");
    if (xsrf && !["GET", "HEAD", "OPTIONS"].includes(request.method)) request.headers.set("X-XSRFToken", xsrf);
    return send(request);
  };
}

/** ui-core's theme for JupyterLab's: its body says whether the theme is light (`data-jp-theme-light`);
 * with no JupyterLab around the page (opened on its own), the system's. */
export function themeFor(light: string | undefined): "ink" | "paper" | "system" {
  if (light === "false") return "ink";
  if (light === "true") return "paper";
  return "system";
}

/** Whether a message comes from JupyterLab: the page's parent frame, on the page's own origin. A child
 * frame, another window or another origin cannot move the panel. */
export function fromHost(
  e: { origin: string; source: unknown },
  page: { location: { origin: string }; parent: unknown },
) {
  return e.origin === page.location.origin && e.source === page.parent && page.parent !== page;
}

/** Applies JupyterLab's theme now and whenever the person switches it (the parent frame's body says
 * `data-jp-theme-light`); with no parent frame, the system's. Returns a function that stops watching. */
export function followTheme(page: Window, apply: (theme: "ink" | "paper" | "system") => void): () => void {
  const host = page.parent === page ? undefined : page.parent.document.body;
  const now = () => apply(themeFor(host?.dataset.jpThemeLight));
  now();
  if (!host) return () => {};
  const watch = new MutationObserver(now);
  watch.observe(host, { attributes: true, attributeFilter: ["data-jp-theme-light"] });
  return () => watch.disconnect();
}

const NOT_CONNECTED: Record<string, string> = {
  not_running: "Code-Ithax is not running, and Jupyter is set not to start it (c.CodeIthax.command).",
  start_failed: "Code-Ithax could not be started. Check that `codeithax` is installed where Jupyter runs.",
  incompatible: "This Code-Ithax server speaks another API version. Update codeithax-jupyter or codeithax.",
};

/** Opens Jupyter's root folder on the server (`POST /codeithax/workspace`, which starts the server when
 * none answers): its workspace ID, or what went wrong in words. */
export async function openWorkspace(
  jupyterBase: string,
  send: (r: Request) => Promise<Response>,
  origin = location.origin,
): Promise<string | { detail: string }> {
  let answer: Response;
  try {
    answer = await send(new Request(`${apiBase(origin, jupyterBase)}/workspace`, { method: "POST" }));
  } catch {
    return { detail: "Jupyter did not answer." };
  }
  const body = (await answer.json().catch(() => ({}))) as { id?: unknown; code?: string; detail?: string };
  if (answer.ok && typeof body.id === "string") return body.id;
  return { detail: NOT_CONNECTED[body.code ?? ""] ?? body.detail ?? `Code-Ithax answered ${answer.status}.` };
}
