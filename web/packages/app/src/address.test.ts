import { useTyped } from "@codeithax/ui-core/views/address.ts";
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

function field() {
  const written: string[] = [];
  const hook = renderHook(({ value, ws }) => useTyped(value, ws, (text) => written.push(text)), {
    initialProps: { value: "", ws: "w1" },
  });
  const type = (text: string) => act(() => hook.result.current.onChange(text));
  return { ...hook, written, type };
}

it("keeps what is typed while an earlier text is on its way to the address", () => {
  const { result, rerender, written, type } = field();
  type("n");
  act(() => void vi.advanceTimersByTime(300));
  expect(written).toEqual(["n"]);
  type("n2");
  rerender({ value: "n", ws: "w1" }); // the router delivers the first write only now
  expect(result.current.value).toBe("n2");
  act(() => void vi.advanceTimersByTime(300));
  expect(written).toEqual(["n", "n2"]);
});

it("shows the address's text when something else changed it, and in another workspace", () => {
  const { result, rerender, written, type } = field();
  type("n");
  rerender({ value: "back", ws: "w1" });
  expect(result.current.value).toBe("back");
  act(() => void vi.advanceTimersByTime(300));
  expect(written.filter((t) => t !== "back")).toEqual([]);
  type("more");
  rerender({ value: "back", ws: "w2" });
  expect(result.current.value).toBe("back");
});

it("writes at once when the field is left, and once only", () => {
  const { result, written, type } = field();
  type("n");
  act(() => result.current.onBlur());
  act(() => result.current.onBlur());
  act(() => void vi.advanceTimersByTime(300));
  expect(written).toEqual(["n"]);
});
