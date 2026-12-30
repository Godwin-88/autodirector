import { useEffect, useId, useState, type ReactNode } from "react";
import { news } from "@/api/news";

export const errorText = (e: unknown) =>
  e instanceof Error ? e.message : "Something went wrong";

export function Field({ label, hint, children }: {
  label: string;
  hint?: string;
  children: (id: string) => ReactNode;
}) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-sm font-medium">{label}</label>
      {children(id)}
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}

export function Notice({ tone = "info", children }: {
  tone?: "info" | "warn" | "error";
  children: ReactNode;
}) {
  const tones = {
    info: "border-border bg-muted text-foreground",
    warn: "border-amber-500 bg-amber-50 text-amber-950",
    error: "border-red-600 bg-red-50 text-red-900",
  };
  return (
    <div role={tone === "error" ? "alert" : "status"} className={`rounded-md border p-3 text-sm ${tones[tone]}`}>
      {children}
    </div>
  );
}

/** Object URL for a protected file; reloads when `version` changes. */
export function useFile(path: string | null, version: string | null) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!path) return;
    let objectUrl: string | null = null;
    let cancelled = false;
    news.file(path).then((blob) => {
      if (cancelled) return;
      objectUrl = URL.createObjectURL(blob);
      setUrl(objectUrl);
    }).catch(() => undefined);
    return () => {
      cancelled = true;
      setUrl(null);
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [path, version]);
  return url;
}

export const selectClass =
  "h-10 w-full rounded-md border border-input bg-background px-3 text-sm";
