import type { ApiClient, SocketLike } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { createContext, useContext } from "react";

export const ApiContext = createContext<ApiClient | null>(null);
export const EventsContext = createContext<"browser" | ((url: string) => SocketLike) | undefined>(undefined);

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

/** The server's hello: its version and what it can do (`capabilities`, ADR-19). */
export type Hello = { version?: string; api_version?: number; capabilities?: string[] };

export function useHello() {
  const api = useApi();
  return useQuery({ queryKey: ["hello"], queryFn: async () => (await api.GET("/api/v1/hello")).data as Hello });
}
