import { useEffect, useState } from "react";
import { request } from "./api";

/** Loads one public endpoint when the page opens. */
export function useFetched<T>(path: string): { data: T | null; failed: boolean } {
  const [result, setResult] = useState<{ data: T | null; failed: boolean }>({ data: null, failed: false });
  useEffect(() => {
    let current = true;
    request<T>(path).then(
      (data) => current && setResult({ data, failed: false }),
      () => current && setResult({ data: null, failed: true }),
    );
    return () => {
      current = false;
    };
  }, [path]);
  return result;
}
