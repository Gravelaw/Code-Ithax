import { describe, expect, it } from "vitest";
import { checkApiVersion } from "./version.ts";

describe("checkApiVersion", () => {
  it("accepts the same major version, newer minors included", () => {
    expect(checkApiVersion("1.0", "0.9")).toBeNull();
    expect(checkApiVersion("1.7", "1.2")).toBeNull();
  });

  it("says which side to update", () => {
    expect(checkApiVersion("2.0", "2.1")).toBe(
      "The Code-Ithax server (Code-Ithax 2.1) speaks API 2.0, and this extension needs 1.x. Update the Code-Ithax extension.",
    );
    expect(checkApiVersion("0.3", undefined)).toMatch(/speaks API 0\.3, .* Update the server\.$/);
    expect(checkApiVersion(undefined, "0.1")).toMatch(/does not say which API version/);
    expect(checkApiVersion("one", "0.1")).toMatch(/does not say which API version/);
  });
});
