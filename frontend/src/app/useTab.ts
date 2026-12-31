import { useSearchParams } from "react-router-dom";

/** The page's tab from the address; choosing another starts that tab without this one's filters,
 * except those named in `keep`. */
export function useTab<T extends string>(
  key: string,
  values: readonly T[],
  keep: readonly string[] = [],
): [value: T, choose: (value: string) => void] {
  const [params, setParams] = useSearchParams();
  const asked = params.get(key);
  const value = values.find((v) => v === asked) ?? values[0]!;
  const choose = (next: string) => {
    const kept = [...params].filter(([k]) => keep.includes(k));
    setParams(next === values[0] ? kept : [...kept, [key, next]]);
  };
  return [value, choose];
}
