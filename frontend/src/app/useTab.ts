import { useSearchParams } from "react-router-dom";

/** The page's tab from the address; choosing another starts that tab without this one's filters. */
export function useTab<T extends string>(
  key: string,
  values: readonly T[],
): [value: T, choose: (value: string) => void] {
  const [params, setParams] = useSearchParams();
  const asked = params.get(key);
  const value = values.find((v) => v === asked) ?? values[0]!;
  return [value, (next) => setParams(next === values[0] ? {} : { [key]: next })];
}
