import { describe, expect, it } from "vitest";
import { apiBase, cookie, jupyterFetch, openWorkspace, themeFor } from "./client.ts";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

describe("the Jupyter page's client", () => {
  it("calls the API under Jupyter's base URL", () => {
    expect(apiBase("http://h:8888", "/")).toBe("http://h:8888/codeithax");
    expect(apiBase("http://h:8888", "/user/ann")).toBe("http://h:8888/user/ann/codeithax");
    expect(apiBase("http://h:8888", "/user/ann/")).toBe("http://h:8888/user/ann/codeithax");
  });

  it("reads one cookie", () => {
    expect(cookie("a=1; _xsrf=2%7Cab; b=3", "_xsrf")).toBe("2|ab");
    expect(cookie("x_xsrf=1", "_xsrf")).toBeUndefined();
    expect(cookie("", "_xsrf")).toBeUndefined();
  });

  it("sends Jupyter's XSRF token with writes only, and its cookies with every request", async () => {
    const sent: Request[] = [];
    const send = jupyterFetch(
      () => "_xsrf=tok",
      async (r) => {
        sent.push(r);
        return new Response(null, { status: 204 });
      },
    );
    await send(new Request("http://h/codeithax/api/v1/ws"));
    await send(new Request("http://h/codeithax/api/v1/ws/w1/notes", { method: "POST", body: "{}" }));
    expect(sent.map((r) => [r.method, r.headers.get("X-XSRFToken"), r.credentials])).toEqual([
      ["GET", null, "same-origin"],
      ["POST", "tok", "same-origin"],
    ]);
  });

  it("opens Jupyter's root folder, or says in words why it could not", async () => {
    const asked: string[] = [];
    const answer = (r: Response) => async (q: Request) => {
      asked.push(`${q.method} ${q.url}`);
      return r;
    };
    expect(await openWorkspace("/", answer(json({ id: "w1", root: "/srv" })), "http://h")).toBe("w1");
    expect(asked).toEqual(["POST http://h/codeithax/workspace"]);
    expect(await openWorkspace("/", answer(json({ code: "start_failed", detail: "x" }, 503)), "http://h")).toEqual({
      detail: "Code-Ithax could not be started. Check that `codeithax` is installed where Jupyter runs.",
    });
    expect(await openWorkspace("/", answer(json({ detail: "Forbidden" }, 403)), "http://h")).toEqual({
      detail: "Forbidden",
    });
    expect(await openWorkspace("/", answer(new Response("oops", { status: 500 })), "http://h")).toEqual({
      detail: "Code-Ithax answered 500.",
    });
    const down = async () => {
      throw new TypeError("network");
    };
    expect(await openWorkspace("/", down, "http://h")).toEqual({ detail: "Jupyter did not answer." });
  });

  it("follows JupyterLab's light or dark theme", () => {
    expect([themeFor("true"), themeFor("false"), themeFor(undefined)]).toEqual(["paper", "ink", "system"]);
  });
});
