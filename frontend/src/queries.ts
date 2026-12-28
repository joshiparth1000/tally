import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
export const money = (n: number) =>
  (n / 100).toLocaleString("en-US", { style: "currency", currency: "USD" });
export function useData<T>(path: string, enabled = true) {
  return useQuery({
    queryKey: ["insights", path],
    queryFn: () => api<T>(path),
    enabled,
    refetchInterval:
      path === "exceptions" ||
      path === "health" ||
      path.startsWith("health/trends?")
        ? 60000
        : false,
    retry: false,
  });
}
