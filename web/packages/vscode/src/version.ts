/** The REST API major version this extension speaks (`API_VERSION` in `codeithax/__init__.py`). */
export const SUPPORTED_API_MAJOR = 1;

/**
 * Checks the `api_version` a server's `/hello` gives. A newer minor version only adds, so it is
 * accepted; another major version, or none, is refused with a message that says what to update.
 */
export function checkApiVersion(apiVersion: unknown, serverVersion: unknown): string | null {
  const shown = typeof serverVersion === "string" && serverVersion ? ` (Code-Ithax ${serverVersion})` : "";
  if (typeof apiVersion !== "string" || !/^\d+\.\d+$/.test(apiVersion)) {
    return `The Code-Ithax server${shown} does not say which API version it speaks. Update the server.`;
  }
  const major = Number(apiVersion.split(".")[0]);
  if (major === SUPPORTED_API_MAJOR) return null;
  const update = major < SUPPORTED_API_MAJOR ? "Update the server" : "Update the Code-Ithax extension";
  return `The Code-Ithax server${shown} speaks API ${apiVersion}, and this extension needs ${SUPPORTED_API_MAJOR}.x. ${update}.`;
}
