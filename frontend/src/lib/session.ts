import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, type Me, setCsrfToken } from "./api";

export function useMe() {
  return useQuery({
    queryKey: ["me"],
    queryFn: async () => {
      try {
        const me = await api<Me>("/auth/me");
        setCsrfToken(me.csrf_token);
        return me;
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
      }
    },
  });
}

/** Call after sign-in, sign-up or sign-out. Clears anything cached for the previous person. */
export function useSetMe() {
  const client = useQueryClient();
  return (me: Me | null) => {
    setCsrfToken(me?.csrf_token ?? "");
    // Update "me" in place (removing it would leave the screen watching a dead query),
    // then drop everything that belonged to the previous person.
    client.setQueryData(["me"], me);
    client.removeQueries({ predicate: (query) => query.queryKey[0] !== "me" && query.queryKey[0] !== "config" });
  };
}
