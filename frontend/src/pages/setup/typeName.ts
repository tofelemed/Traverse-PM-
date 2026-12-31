import { useQuery } from "@tanstack/react-query";
import { fetchAssetTypes } from "../../api/registry";

/** Names equipment types by their code; the code itself until the types are loaded. */
export function useTypeName(): (code: string) => string {
  const types = useQuery({
    queryKey: ["asset-types"],
    queryFn: ({ signal }) => fetchAssetTypes(signal),
  });
  return (code) => types.data?.find((t) => t.code === code)?.name ?? code;
}
