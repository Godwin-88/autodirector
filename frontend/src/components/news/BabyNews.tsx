import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ApiError, getAdminKey, news, setAdminKey, type Country, type EpisodeList, type Show } from "@/api/news";
import { Cast, ShowForm } from "./ShowSetup";
import { Trends } from "./Trends";
import { EpisodeReview } from "./EpisodeReview";
import { errorText, Field, Notice, selectClass } from "./shared";

type View = "topics" | "episodes" | "setup";
const VIEWS: { id: View; label: string }[] = [
  { id: "topics", label: "Topics" },
  { id: "episodes", label: "Episodes" },
  { id: "setup", label: "Show and cast" },
];

export function BabyNews() {
  const [countries, setCountries] = useState<Country[]>([]);
  const [shows, setShows] = useState<Show[] | null>(null);
  const [showId, setShowId] = useState<string | null>(null);
  const [view, setView] = useState<View>("topics");
  const [list, setList] = useState<EpisodeList | null>(null);
  const [episodeId, setEpisodeId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [needsKey, setNeedsKey] = useState(false);
  const [key, setKey] = useState(getAdminKey());

  const loadShows = useCallback(async () => {
    try {
      const [c, s] = await Promise.all([news.countries(), news.shows()]);
      setCountries(c);
      setShows(s);
      setShowId((id) => id ?? s[0]?.id ?? null);
      setNeedsKey(false);
      setError(null);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setNeedsKey(true);
      else setError(errorText(e));
    }
  }, []);
  useEffect(() => { loadShows(); }, [loadShows]);

  const loadEpisodes = useCallback(() => {
    if (showId) news.episodes(showId).then(setList).catch((e) => setError(errorText(e)));
  }, [showId]);
  useEffect(() => { loadEpisodes(); }, [loadEpisodes]);

  const exportLeads = async (id: string) => {
    try {
      const url = URL.createObjectURL(await news.file(`/shows/${id}/leads.csv`));
      const link = document.createElement("a");
      link.href = url;
      link.download = "leads.csv";
      link.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(errorText(e));
    }
  };

  const removeLead = (id: string) => {
    const email = prompt("Email address to remove from the sign-up list:")?.trim();
    if (email) news.removeLead(id, email).then(() => alert(`${email} is not on the list any more.`)).catch((e) => setError(errorText(e)));
  };

  if (needsKey) {
    return (
      <form className="max-w-sm space-y-3" onSubmit={(e) => { e.preventDefault(); setAdminKey(key); loadShows(); }}>
        <Notice tone="warn">Enter the admin key to open Baby News.</Notice>
        <Field label="Admin key">
          {(id) => <Input id={id} type="password" autoComplete="current-password" value={key} onChange={(e) => setKey(e.target.value)} />}
        </Field>
        <Button type="submit">Open</Button>
      </form>
    );
  }
  if (!shows) return error ? <Notice tone="error">{error}</Notice> : <p className="text-sm">Loading…</p>;

  const show = shows.find((s) => s.id === showId);
  if (!show) {
    return <ShowForm countries={countries} onSaved={(s) => { setShowId(s.id); setView("setup"); loadShows(); }} />;
  }
  const voices = countries.find((c) => c.code === show.country)?.voices ?? [];
  const jokes = Object.entries(list?.balance.jokes ?? {});

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        {shows.length > 1
          ? <select aria-label="Show" className={`${selectClass} w-auto`} value={show.id}
              onChange={(e) => { setShowId(e.target.value); setEpisodeId(null); }}>
              {shows.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
          : <h2 className="text-lg font-semibold">{show.name}</h2>}
        <nav className="flex gap-1" aria-label="Baby News sections">
          {VIEWS.map((v) => (
            <Button key={v.id} size="sm" variant={view === v.id ? "default" : "ghost"}
              aria-current={view === v.id ? "page" : undefined} onClick={() => setView(v.id)}>
              {v.label}
            </Button>
          ))}
        </nav>
      </div>
      {error && <Notice tone="error">{error}</Notice>}

      {view === "topics" && (
        <Trends key={show.id} show={show}
          onCreated={(id) => { setEpisodeId(id); setView("episodes"); loadEpisodes(); }} />
      )}

      {view === "setup" && (
        <div className="space-y-6">
          <ShowForm key={show.id} show={show} countries={countries} onSaved={loadShows} />
          <Cast show={show} voices={voices} onChanged={loadShows} />
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => exportLeads(show.id)}>Export email sign-ups</Button>
            <Button variant="ghost" onClick={() => removeLead(show.id)}>Remove an email</Button>
          </div>
        </div>
      )}

      {view === "episodes" && (
        <div className="space-y-5">
          {jokes.length > 1 && (
            <p className="text-sm">Jokes at each side's expense: {jokes.map(([camp, n]) => `${camp} ${n}`).join(" · ")}</p>
          )}
          {list?.balance.warning && <Notice tone="warn">{list.balance.warning}. Balance it in the next episodes.</Notice>}
          {list?.episodes.length === 0 && <Notice>No episodes yet. Pick a topic to write the first script.</Notice>}
          <div className="flex flex-wrap gap-2">
            {list?.episodes.map((e) => (
              <Button key={e.id} size="sm" variant={e.id === episodeId ? "secondary" : "outline"}
                className="h-auto max-w-full whitespace-normal py-2 text-left" aria-pressed={e.id === episodeId}
                onClick={() => setEpisodeId(e.id)}>
                {e.title} ({e.has_final && e.status === "done" ? "final" : e.status})
              </Button>
            ))}
          </div>
          {episodeId && (
            <EpisodeReview key={episodeId} id={episodeId} cast={show.characters.map((c) => c.name)}
              onChanged={loadEpisodes} onDeleted={() => { setEpisodeId(null); loadEpisodes(); }} />
          )}
        </div>
      )}
    </div>
  );
}
