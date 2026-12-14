import { describe, expect, it } from "vitest";
import { allowed, forward } from "./proxy.ts";

describe("panel requests", () => {
  it("lets a panel reach the API and nothing else", () => {
    expect(allowed("GET", "/api/v1/ws/w1/symbol?id=a%2F..%2Fb")).toBe(true); // a query may hold anything
    expect(allowed("DELETE", "/api/v1/ws/w1/notes/n1")).toBe(true);
    for (const [method, path] of [
      ["GET", "/launch?token=x"],
      ["GET", "/api/v1/../launch"],
      ["GET", "/api/v1/ws/./x"],
      ["GET", "/api/v1//evil"],
      ["GET", "/api/v1/ws\\..\\x"],
      ["GET", "http://example.com/api/v1/ws"],
      ["GET", "/api/v1/%2e%2e/%2e%2e/launch?next=/x"],
      ["GET", "/api/v1/.%2E/.%2e/launch"],
      ["GET", "/api/v1/ws%2f..%2flaunch"],
      ["GET", "/api/v1/ws%5C..%5Claunch"],
      ["GET", "/api/v1/ws/\t../launch"],
      ["CONNECT", "/api/v1/ws"],
      ["get", "/api/v1/ws"],
    ])
      expect(allowed(method as string, path as string), `${method} ${path}`).toBe(false);
  });

  it("sends an allowed request with its body and type, and answers a refused one without sending", async () => {
    const sent: [string, RequestInit][] = [];
    const send = async (path: string, init: RequestInit) => {
      sent.push([path, init]);
      return new Response('{"ok":1}', { status: 201, headers: { "content-type": "application/json" } });
    };
    expect(
      await forward(
        {
          kind: "fetch",
          id: 4,
          method: "POST",
          path: "/api/v1/ws/w1/notes",
          contentType: "application/json",
          body: "{}",
        },
        send,
      ),
    ).toEqual({ kind: "fetch", id: 4, status: 201, contentType: "application/json", body: '{"ok":1}' });
    expect(sent).toEqual([
      ["/api/v1/ws/w1/notes", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }],
    ]);
    // A GET carries no body, whatever the page sent.
    await forward({ kind: "fetch", id: 5, method: "GET", path: "/api/v1/ws", body: "x" }, send);
    expect(sent[1]).toEqual(["/api/v1/ws", { method: "GET" }]);
    const refused = await forward({ kind: "fetch", id: 6, method: "GET", path: "/launch" }, send);
    expect([refused.status, refused.contentType, sent.length]).toEqual([400, "application/problem+json", 2]);
    const gone = await forward({ kind: "fetch", id: 7, method: "GET", path: "/api/v1/ws" }, async () => {
      throw new Error("ECONNREFUSED");
    });
    expect([gone.status, JSON.parse(gone.body).detail]).toEqual([
      502,
      "The Code-Ithax server did not answer: ECONNREFUSED",
    ]);
  });
});
