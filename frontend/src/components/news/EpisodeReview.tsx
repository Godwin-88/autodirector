import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { news, type Episode, type Shot, type ShotInput } from "@/api/news";
import { errorText, Field, Notice, selectClass, useFile } from "./shared";

const PLATFORM_NAMES: Record<string, string> = {
  tiktok: "TikTok", instagram: "Instagram", facebook: "Facebook", youtube: "YouTube",
};
const BUSY = ["writing", "rendering"];

function ShotRow({ shot, cast, locked, onSave, onDelete }: {
  shot: Shot;
  cast: string[];
  locked: boolean;
  onSave: (body: ShotInput) => Promise<void>;
  onDelete: () => void;
}) {
  const [draft, setDraft] = useState<ShotInput | null>(null);
  if (draft) {
    const set = (patch: Partial<ShotInput>) => setDraft({ ...draft, ...patch });
    return (
      <li className="space-y-3 rounded-md border bg-card p-3">
        <Field label="Speaker">
          {(id) => (
            <select id={id} className={selectClass} value={draft.speaker} onChange={(e) => set({ speaker: e.target.value })}>
              {!cast.includes(draft.speaker) && <option>{draft.speaker}</option>}
              {cast.map((name) => <option key={name}>{name}</option>)}
            </select>
          )}
        </Field>
        <Field label="Line">{(id) => <Textarea id={id} value={draft.line} onChange={(e) => set({ line: e.target.value })} />}</Field>
        <Field label="Action">{(id) => <Input id={id} value={draft.action} onChange={(e) => set({ action: e.target.value })} />}</Field>
        <Field label="Camera">{(id) => <Input id={id} value={draft.camera} onChange={(e) => set({ camera: e.target.value })} />}</Field>
        <div className="flex gap-2">
          <Button size="sm" disabled={!draft.line.trim()} onClick={async () => { await onSave(draft); setDraft(null); }}>Save shot</Button>
          <Button size="sm" variant="ghost" onClick={() => setDraft(null)}>Cancel</Button>
        </div>
      </li>
    );
  }
  return (
    <li className="flex gap-3 rounded-md border bg-card p-3">
      <span className="w-6 text-sm text-muted-foreground">{shot.position}</span>
      <div className="min-w-0 flex-1 text-sm">
        <p><strong>{shot.speaker}:</strong> {shot.line}</p>
        {shot.action && <p className="italic text-muted-foreground">{shot.action}</p>}
        {shot.error && <p className="text-red-700">Failed: {shot.error}</p>}
        {shot.final_ready && <p className="text-xs text-muted-foreground">Final clip ready</p>}
      </div>
      {!locked && (
        <div className="flex shrink-0 flex-col">
          <Button size="sm" variant="ghost" aria-label={`Edit shot ${shot.position}`}
            onClick={() => setDraft({ speaker: shot.speaker, line: shot.line, action: shot.action, camera: shot.camera })}>
            Edit
          </Button>
          <Button size="sm" variant="ghost" aria-label={`Delete shot ${shot.position}`} onClick={onDelete}>Delete</Button>
        </div>
      )}
    </li>
  );
}

function Results({ episode }: { episode: Episode }) {
  const [copied, setCopied] = useState("");
  const [error, setError] = useState<string | null>(null);
  return (
    <section className="space-y-3">
      <h4 className="font-semibold">Post and track</h4>
      <p className="text-sm text-muted-foreground">
        The same vertical video works on every platform. Each link counts its own clicks.
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead><tr className="border-b">
            <th className="py-2 pr-3">Platform</th><th className="pr-3">Views</th>
            <th className="pr-3">Clicks</th><th className="pr-3">Sign-ups</th><th>Post text</th>
          </tr></thead>
          <tbody>
            {episode.links.map((l) => (
              <tr key={l.platform} className="border-b">
                <td className="py-2 pr-3">{PLATFORM_NAMES[l.platform] ?? l.platform}</td>
                <td className="pr-3">
                  <Input
                    className="h-9 w-28" type="number" min={0} defaultValue={l.views} aria-label={`Views on ${l.platform}`}
                    onBlur={(e) => {
                      const views = Number(e.target.value);
                      if (views !== l.views)
                        news.setViews(episode.id, l.platform, views).then(() => setError(null)).catch((x) => setError(errorText(x)));
                    }}
                  />
                </td>
                <td className="pr-3">{l.clicks}</td>
                <td className="pr-3">{l.signups}</td>
                <td>
                  <Button size="sm" variant="outline"
                    onClick={() => navigator.clipboard.writeText(l.post).then(() => setCopied(l.platform)).catch(() => setError("Your browser blocked copying"))}>
                    {copied === l.platform ? "Copied" : "Copy"}
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export function EpisodeReview({ id, cast, onChanged, onDeleted }: {
  id: string;
  cast: string[];
  onChanged: () => void;
  onDeleted: () => void;
}) {
  const [episode, setEpisode] = useState<Episode | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const kind = episode?.has_final ? "final" : episode?.has_preview ? "preview" : null;
  const video = useFile(kind && `/episodes/${id}/video/${kind}`, episode?.video_version ?? null);
  const working = !!episode && BUSY.includes(episode.status) && !episode.stale;
  const status = episode?.status;

  const load = useCallback(
    () => news.episode(id).then(setEpisode).catch((e) => setError(errorText(e))),
    [id]
  );
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(load, 3000);
    return () => clearInterval(timer);
  }, [working, load]);
  useEffect(() => { if (status) onChanged(); }, [status, onChanged]);

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      await load();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  if (!episode) return error ? <Notice tone="error">{error}</Notice> : <p className="text-sm">Loading…</p>;
  const locked = working || busy;
  const blocks = episode.issues.filter((i) => i.severity === "block");
  const warnings = episode.issues.filter((i) => i.severity === "warn");
  const rendered = episode.shots.filter((s) => (episode.provider === "wan" ? s.final_ready : s.preview_ready)).length;

  return (
    <div className="space-y-5">
      <div>
        <h3 className="text-lg font-semibold">{episode.title || episode.topic}</h3>
        <p className="text-sm text-muted-foreground">
          {episode.shots.length > 0 && `${episode.shots.length} shots, about ${episode.estimated_secs} seconds`}
        </p>
      </div>
      {error && <Notice tone="error">{error}</Notice>}
      {episode.status === "writing" && working && <Notice>Writing the script. This usually takes under a minute.</Notice>}
      {episode.status === "rendering" && working && <Notice>Making the video: {rendered} of {episode.shots.length} shots ready.</Notice>}
      {episode.stale && <Notice tone="warn">This has been stuck for over 30 minutes. Check the background worker, then try again.</Notice>}
      {episode.status === "failed" && <Notice tone="error">{episode.error}</Notice>}
      {blocks.length > 0 && (
        <Notice tone="error">Fix before approving:
          <ul className="list-disc pl-5">{blocks.map((i) => <li key={i.message}>{i.message}</li>)}</ul>
        </Notice>
      )}
      {warnings.length > 0 && (
        <Notice tone="warn">Check these yourself:
          <ul className="list-disc pl-5">
            {warnings.map((i) => <li key={i.message}>{i.message}{i.source === "ai" && " (AI reviewer, first draft)"}</li>)}
          </ul>
        </Notice>
      )}
      <div className="grid gap-6 lg:grid-cols-[1fr_280px]">
        <ol className="space-y-2">
          {episode.shots.map((s) => (
            <ShotRow
              key={s.id} shot={s} cast={cast} locked={locked}
              onSave={(body) => run(() => news.saveShot(id, s.id, body))}
              onDelete={() => confirm(`Delete shot ${s.position}?`) && run(() => news.deleteShot(id, s.id))}
            />
          ))}
        </ol>
        <div className="space-y-3">
          {video && (
            <>
              <video src={video} controls playsInline className="w-full rounded-lg bg-black" />
              <a className="block text-sm text-primary underline" href={video} download={`${episode.title || "episode"}-${kind}.mp4`}>
                Download {kind === "final" ? "final video" : "rough cut"}
              </a>
            </>
          )}
          {episode.shots.length > 0 && (
            <>
              <Button className="w-full" variant={episode.has_preview ? "outline" : "default"} disabled={locked || blocks.length > 0}
                onClick={() => run(() => news.approve(id, "preview"))}>
                Make free rough cut
              </Button>
              <Button className="w-full" variant={episode.has_preview ? "default" : "outline"} disabled={locked || blocks.length > 0}
                onClick={() => confirm(
                  `Approve this script and make the final video? Wan will charge for about ${episode.unpaid_secs} seconds of video.`
                ) && run(() => news.approve(id, "wan"))}>
                Approve and make final video
              </Button>
              <p className="text-xs text-muted-foreground">The final video costs money: about {episode.unpaid_secs} seconds still to generate.</p>
            </>
          )}
          <Button className="w-full" variant="ghost" disabled={locked}
            onClick={() => (episode.shots.length === 0 || confirm("Replace this script with a new one?")) && run(() => news.rewrite(id))}>
            Write a new script
          </Button>
          <Button className="w-full" variant="ghost" disabled={locked}
            onClick={() => confirm("Delete this episode?") && news.deleteEpisode(id).then(onDeleted).catch((e) => setError(errorText(e)))}>
            Delete episode
          </Button>
        </div>
      </div>
      <details className="text-sm">
        <summary className="cursor-pointer font-medium">Facts behind this script</summary>
        <p className="mt-2 whitespace-pre-wrap">{episode.facts}</p>
      </details>
      {(episode.has_final || episode.has_preview) && <Results episode={episode} />}
    </div>
  );
}
