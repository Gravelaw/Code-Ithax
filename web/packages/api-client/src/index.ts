import createClient, { type Middleware } from "openapi-fetch";
import type { paths } from "./generated/schema.d.ts";

export type { components, paths } from "./generated/schema.d.ts";

/** RFC 9457 problem details, the error body of every failed API call (ADR-23). */
export type Problem = { type?: string; title?: string; status: number; detail?: string; code?: string };

export class ApiError extends Error {
  readonly problem: Problem;
  constructor(problem: Problem) {
    super(problem.detail ?? problem.title ?? `HTTP ${problem.status}`);
    this.name = "ApiError";
    this.problem = problem;
  }
}

const throwProblems: Middleware = {
  async onResponse({ response }) {
    if (response.ok) return undefined;
    const body: unknown = await response
      .clone()
      .json()
      .catch(() => ({}));
    throw new ApiError({ status: response.status, ...(typeof body === "object" ? body : {}) } as Problem);
  },
};

/**
 * Typed client for the local REST API. The browser authenticates with the HttpOnly cookie that
 * /launch sets (ADR-18), so requests go to the same origin with credentials and no token in JS.
 */
export function createApiClient(options: { baseUrl?: string; fetch?: typeof fetch } = {}) {
  const client = createClient<paths>({
    baseUrl: options.baseUrl ?? "",
    credentials: "same-origin",
    ...(options.fetch ? { fetch: options.fetch } : {}),
  });
  client.use(throwProblems);
  return client;
}

export type ApiClient = ReturnType<typeof createApiClient>;

export {
  type EventStreamOptions,
  openEventStream,
  type ServerEvent,
  type SocketLike,
  type StreamStatus,
} from "./events.ts";
