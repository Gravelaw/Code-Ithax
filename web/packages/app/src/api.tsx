import type { ApiClient } from "@codeithax/api-client";
import { createContext, useContext } from "react";

export const ApiContext = createContext<ApiClient | null>(null);

export function useApi(): ApiClient {
  const api = useContext(ApiContext);
  if (!api) throw new Error("useApi needs an ApiContext provider");
  return api;
}

/** openapi-fetch types `data` as possibly undefined; failed calls already throw ApiError (api-client). */
export function must<T>(data: T | undefined): T {
  if (data === undefined) throw new Error("empty API response");
  return data;
}
