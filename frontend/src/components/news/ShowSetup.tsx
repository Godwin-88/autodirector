import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { news, type Character, type CharacterInput, type Country, type Show, type ShowInput } from "@/api/news";
import { errorText, Field, Notice, selectClass, useFile } from "./shared";

const EMPTY_SHOW: ShowInput = {
  name: "", country: "KE", premise: "", location: "", language: "English with some Swahili",
  running_gags: "", destination_url: "",
};
const EMPTY_CHARACTER: CharacterInput = {
  name: "", based_on: "", aliases: [], camp: "", personality: "",
  voice: "en-KE-ChilembaNeural", rate: 0, pitch: 40,
};

export function ShowForm({ show, countries, onSaved }: {
  show?: Show;
  countries: Country[];
  onSaved: (show: Show) => void;
}) {
  const [form, setForm] = useState<ShowInput>(show ?? EMPTY_SHOW);
  const [message, setMessage] = useState<{ tone: "info" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (patch: Partial<ShowInput>) => setForm((f) => ({ ...f, ...patch }));

  const run = async (action: () => Promise<Show>, done: string) => {
    setBusy(true);
    setMessage(null);
    try {
      onSaved(await action());
      setMessage({ tone: "info", text: done });
    } catch (e) {
      setMessage({ tone: "error", text: errorText(e) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      className="space-y-4 rounded-lg border bg-card p-5"
      onSubmit={(e) => {
        e.preventDefault();
        run(() => news.saveShow(form, show?.id), "Show saved.");
      }}
    >
      <h3 className="font-semibold">{show ? "Show settings" : "Create your show"}</h3>
      <div className="grid gap-4 md:grid-cols-2">
        <Field label="Show name">
          {(id) => <Input id={id} required value={form.name} onChange={(e) => set({ name: e.target.value })} />}
        </Field>
        <Field label="Country">
          {(id) => (
            <select id={id} className={selectClass} value={form.country} onChange={(e) => set({ country: e.target.value })}>
              {countries.map((c) => <option key={c.code} value={c.code}>{c.name}</option>)}
            </select>
          )}
        </Field>
        <Field label="Language" hint="Tell the writer how to mix languages.">
          {(id) => <Input id={id} value={form.language} onChange={(e) => set({ language: e.target.value })} />}
        </Field>
        <Field label="Website for tracked links" hint="Leave empty to use the built-in sign-up page.">
          {(id) => <Input id={id} type="url" placeholder="https://" value={form.destination_url} onChange={(e) => set({ destination_url: e.target.value })} />}
        </Field>
      </div>
      <Field label="Premise" hint="Shown on the sign-up page too.">
        {(id) => <Textarea id={id} value={form.premise} onChange={(e) => set({ premise: e.target.value })} />}
      </Field>
      <Field label="Location" hint="Where every episode happens, for example a nursery with a tiny podium.">
        {(id) => <Input id={id} value={form.location} onChange={(e) => set({ location: e.target.value })} />}
      </Field>
      <Field label="Running jokes">
        {(id) => <Input id={id} value={form.running_gags} onChange={(e) => set({ running_gags: e.target.value })} />}
      </Field>
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      <div className="flex flex-wrap items-center gap-4">
        <Button type="submit" disabled={busy}>{show ? "Save settings" : "Create show"}</Button>
        {show && (
          <label className="text-sm">
            Background music{show.has_music ? " (added)" : ""}{" "}
            <input
              type="file" accept="audio/*" disabled={busy}
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) run(() => news.uploadMusic(show.id, file), "Music saved.");
              }}
            />
          </label>
        )}
      </div>
      {show && (
        <p className="text-sm text-muted-foreground">
          Sign-up page for your profiles:{" "}
          <a className="text-primary underline" href={show.landing_url} target="_blank" rel="noreferrer">{show.landing_url}</a>
        </p>
      )}
    </form>
  );
}

function CharacterCard({ showId, character, voices, onChanged, onCancel }: {
  showId: string;
  character?: Character;
  voices: Country["voices"];
  onChanged: () => Promise<void>;
  onCancel?: () => void;
}) {
  const [form, setForm] = useState<CharacterInput>(character ?? EMPTY_CHARACTER);
  const [aliases, setAliases] = useState((character?.aliases ?? []).join(", "));
  const [isCartoon, setIsCartoon] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const picture = useFile(character?.has_image ? `/characters/${character.id}/image` : null, character?.image_version ?? null);
  const set = (patch: Partial<CharacterInput>) => setForm((f) => ({ ...f, ...patch }));

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      await onChanged();
      onCancel?.();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      className="space-y-3 rounded-lg border bg-card p-4"
      onSubmit={(e) => {
        e.preventDefault();
        const list = aliases.split(",").map((a) => a.trim()).filter(Boolean);
        run(() => news.saveCharacter(showId, { ...form, aliases: list }, character?.id));
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Character name">
          {(id) => <Input id={id} required placeholder="Baby Boss" value={form.name} onChange={(e) => set({ name: e.target.value })} />}
        </Field>
        <Field label="Plays (politician)" hint="Leave empty for a made-up baby.">
          {(id) => <Input id={id} value={form.based_on} onChange={(e) => set({ based_on: e.target.value })} />}
        </Field>
        <Field label="Names used in headlines" hint="Separate with commas.">
          {(id) => <Input id={id} value={aliases} onChange={(e) => setAliases(e.target.value)} />}
        </Field>
        <Field label="Political side" hint="Used to keep the jokes balanced. Empty means neutral.">
          {(id) => <Input id={id} placeholder="Government" value={form.camp} onChange={(e) => set({ camp: e.target.value })} />}
        </Field>
        <Field label="Voice">
          {(id) => (
            <select id={id} className={selectClass} value={form.voice} onChange={(e) => set({ voice: e.target.value })}>
              {voices.map((v) => <option key={v.id} value={v.id}>{v.label}</option>)}
            </select>
          )}
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Pitch">
            {(id) => <Input id={id} type="number" min={-100} max={100} value={form.pitch} onChange={(e) => set({ pitch: Number(e.target.value) })} />}
          </Field>
          <Field label="Speed %">
            {(id) => <Input id={id} type="number" min={-50} max={50} value={form.rate} onChange={(e) => set({ rate: Number(e.target.value) })} />}
          </Field>
        </div>
      </div>
      <Field label="Personality and habits">
        {(id) => <Input id={id} value={form.personality} onChange={(e) => set({ personality: e.target.value })} />}
      </Field>
      {character && (
        <div className="flex gap-3 border-t pt-3">
          {picture
            ? <img src={picture} alt={`${character.name} picture`} className="h-24 w-16 rounded object-cover" />
            : <div className="flex h-24 w-16 items-center justify-center rounded bg-muted text-center text-xs">No picture</div>}
          <div className="space-y-2 text-sm">
            <label className="flex items-start gap-2">
              <input type="checkbox" className="mt-1" checked={isCartoon} onChange={(e) => setIsCartoon(e.target.checked)} />
              This is a clothed cartoon baby, not a photo or realistic likeness.
            </label>
            <input
              type="file" accept="image/png,image/jpeg,image/webp" aria-label={`Picture for ${character.name}`}
              disabled={!isCartoon || busy}
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) run(() => news.uploadPicture(character.id, file));
              }}
            />
          </div>
        </div>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      <div className="flex gap-2">
        <Button size="sm" type="submit" disabled={busy}>{character ? "Save" : "Add character"}</Button>
        {character && (
          <Button size="sm" type="button" variant="ghost" disabled={busy}
            onClick={() => confirm(`Remove ${character.name} from the cast?`) && run(() => news.deleteCharacter(character.id))}>
            Remove
          </Button>
        )}
        {onCancel && <Button size="sm" type="button" variant="ghost" onClick={onCancel}>Cancel</Button>}
      </div>
    </form>
  );
}

export function Cast({ show, voices, onChanged }: {
  show: Show;
  voices: Country["voices"];
  onChanged: () => Promise<void>;
}) {
  const [adding, setAdding] = useState(false);
  return (
    <section className="space-y-4">
      <div className="flex items-center justify-between">
        <h3 className="font-semibold">Cast</h3>
        {!adding && <Button size="sm" variant="outline" onClick={() => setAdding(true)}>Add a character</Button>}
      </div>
      {show.characters.length < 2 && (
        <Notice>Add at least two characters. A neutral baby who asks innocent questions works well.</Notice>
      )}
      <div className="grid gap-4 xl:grid-cols-2">
        {adding && <CharacterCard showId={show.id} voices={voices} onChanged={onChanged} onCancel={() => setAdding(false)} />}
        {show.characters.map((c) => (
          <CharacterCard key={c.id} showId={show.id} character={c} voices={voices} onChanged={onChanged} />
        ))}
      </div>
    </section>
  );
}
