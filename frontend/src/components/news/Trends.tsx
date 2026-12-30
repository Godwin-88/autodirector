import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { news, type Show, type Topic } from "@/api/news";
import { errorText, Field, Notice, selectClass } from "./shared";

const PLATFORM_NAMES: Record<string, string> = { google: "Google", youtube: "YouTube", x: "X" };
const LENGTHS = [
  { secs: 40, label: "Short, about 40 seconds" },
  { secs: 75, label: "Main, about 75 seconds" },
  { secs: 115, label: "Long, just under 2 minutes" },
];

export function Trends({ show, onCreated }: { show: Show; onCreated: (id: string) => void }) {
  const [topics, setTopics] = useState<Topic[] | null>(null);
  const [sources, setSources] = useState<Record<string, string>>({});
  const [targetSecs, setTargetSecs] = useState(75);
  const [refreshing, setRefreshing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [topic, setTopic] = useState("");
  const [facts, setFacts] = useState("");

  const load = useCallback(
    () => news.topics(show.country).then(setTopics).catch((e) => setError(errorText(e))),
    [show.country]
  );
  useEffect(() => { load(); }, [load]);

  const refresh = async () => {
    setRefreshing(true);
    setError(null);
    try {
      const { task_id } = await news.refreshTopics(show.country);
      for (let attempt = 0; ; attempt++) {
        await new Promise((r) => setTimeout(r, 2000));
        const state = await news.refreshStatus(task_id);
        if (state.done) {
          if (!state.ok) throw new Error("The trend search failed. Check the worker log.");
          setSources(state.sources);
          break;
        }
        if (attempt >= 60) throw new Error("No answer yet. Check that the background worker is running.");
      }
      await load();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setRefreshing(false);
    }
  };

  const create = async (body: { topic_id?: string; topic?: string; facts?: string }) => {
    setBusy(true);
    setError(null);
    try {
      const { id } = await news.createEpisode(show.id, { ...body, target_secs: targetSecs });
      onCreated(id);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const problems = Object.entries(sources).filter(([, s]) => !s.startsWith("ok"));
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end gap-4">
        <div className="w-64">
          <Field label="Episode length">
            {(id) => (
              <select id={id} className={selectClass} value={targetSecs} onChange={(e) => setTargetSecs(Number(e.target.value))}>
                {LENGTHS.map((l) => <option key={l.secs} value={l.secs}>{l.label}</option>)}
              </select>
            )}
          </Field>
        </div>
        <Button onClick={refresh} disabled={refreshing}>{refreshing ? "Searching…" : "Find today's topics"}</Button>
        {topics?.[0] && (
          <p className="pb-2 text-sm text-muted-foreground">
            Last search: {new Date(topics[0].fetched_at).toLocaleString()}
          </p>
        )}
      </div>
      {error && <Notice tone="error">{error}</Notice>}
      {problems.length > 0 && (
        <Notice tone="warn">
          Some sources were not used:
          <ul className="list-disc pl-5">{problems.map(([name, s]) => <li key={name}>{name}: {s}</li>)}</ul>
        </Notice>
      )}
      {topics?.length === 0 && <Notice>No topics yet. Search for today's topics, or type your own below.</Notice>}
      <ul className="space-y-3">
        {topics?.map((t) => (
          <li key={t.id} className="rounded-lg border bg-card p-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0 flex-1">
                <p className="font-medium">{t.title}</p>
                <p className="text-sm text-muted-foreground">
                  {t.source_count} news {t.source_count === 1 ? "source" : "sources"}
                  {t.trending_on.length > 0 && ` · trending on ${t.trending_on.map((p) => PLATFORM_NAMES[p] ?? p).join(", ")}`}
                </p>
              </div>
              {t.usable
                ? <Button size="sm" disabled={busy} onClick={() => create({ topic_id: t.id })}>Write a script</Button>
                : <span className="text-sm text-muted-foreground">
                    {t.blocked_reason ? `Off limits: ${t.blocked_reason}` : "Needs a second source"}
                  </span>}
            </div>
            <details className="mt-2 text-sm">
              <summary className="cursor-pointer">Read the reports</summary>
              <ul className="mt-2 space-y-1">
                {t.articles.map((a) => (
                  <li key={a.url}>
                    <a className="text-primary underline" href={a.url} target="_blank" rel="noreferrer">{a.title}</a> ({a.source})
                  </li>
                ))}
              </ul>
            </details>
          </li>
        ))}
      </ul>
      <form
        className="space-y-3 rounded-lg border bg-card p-4"
        onSubmit={(e) => { e.preventDefault(); create({ topic, facts }); }}
      >
        <h3 className="font-semibold">Use your own topic</h3>
        <Field label="Topic">
          {(id) => <Input id={id} required value={topic} onChange={(e) => setTopic(e.target.value)} />}
        </Field>
        <Field label="Facts" hint="Paste what the news reported. The script may only joke about these facts.">
          {(id) => <Textarea id={id} required value={facts} onChange={(e) => setFacts(e.target.value)} />}
        </Field>
        <Button type="submit" variant="outline" disabled={busy}>Write a script</Button>
      </form>
    </div>
  );
}
