import { describe, expect, it } from "vitest";
import { ApiError, createApiClient } from "./index.ts";

function fakeFetch(status: number, body: unknown) {
  const calls: Request[] = [];
  const fn = async (req: Request) => {
    calls.push(req);
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  };
  return { calls, fn: fn as unknown as typeof fetch };
}

describe("api client", () => {
  it("sends filters as query parameters on the same origin", async () => {
    const f = fakeFetch(200, { items: [] });
    const api = createApiClient({ baseUrl: "http://127.0.0.1:1", fetch: f.fn });
    await api.GET("/api/v1/ws/{ws}/symbols", {
      params: { path: { ws: "w1" }, query: { q: "area", kind: ["function", "method"], lang: ["py"] } },
    });
    const url = new URL(f.calls[0]?.url ?? "");
    expect(url.pathname).toBe("/api/v1/ws/w1/symbols");
    // Arrays go out as repeated parameters, which the server combines (comma lists work too).
    expect(url.searchParams.getAll("kind")).toEqual(["function", "method"]);
    expect(url.searchParams.getAll("lang")).toEqual(["py"]);
    expect(f.calls[0]?.credentials).toBe("same-origin");
  });

  it("turns problem details into ApiError", async () => {
    const f = fakeFetch(401, { title: "Unauthorized", status: 401, code: "unauthorized" });
    const api = createApiClient({ baseUrl: "http://127.0.0.1:1", fetch: f.fn });
    await expect(api.GET("/api/v1/hello")).rejects.toBeInstanceOf(ApiError);
  });
});
