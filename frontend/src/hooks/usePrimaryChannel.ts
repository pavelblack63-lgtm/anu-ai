import { useQuery } from "@tanstack/react-query";

import { apiRequest } from "@/lib/api";
import type { Channel } from "@/types";

export function usePrimaryChannel(enabled = true) {
  return useQuery({
    queryKey: ["channels", "primary"],
    queryFn: () => apiRequest<Channel | null>("/channels/primary"),
    enabled,
  });
}
