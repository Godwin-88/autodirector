const BASE = "/api/v1/news";
const KEY_STORAGE = "babyNewsAdminKey";

export interface Voice { id: string; label: string }
export interface Country { code: string; name: string; voices: Voice[] }

export interface CharacterInput {
  name: string;
  based_on: string;
  aliases: string[];
  camp: string;
  personality: string;
  voice: string;
  rate: number;
  pitch: number;
}
export interface Character extends CharacterInput {
  id: string;
  has_image: boolean;
  image_version: string | null;
}

export interface ShowInput {
  name: string;
  country: string;
  premise: string;
  location: string;
  language: string;
  style_prompt?: string;
  running_gags: string;
  destination_url: string;
}
export interface Show extends Required<ShowInput> {
  id: string;
  has_music: boolean;
  landing_url: string;
  characters: Character[];
}

export interface Topic {
  id: string;
  title: string;
  articles: { title: string; source: string; url: string }[];
  trending_on: string[];
  source_count: number;
  score: number;
  blocked_reason: string | null;
  usable: boolean;
  fetched_at: string;
}

export type EpisodeStatus = "writing" | "review" | "rendering" | "done" | "failed";
export interface EpisodeSummary {
  id: string;
  title: string;
  status: EpisodeStatus;
  has_final: boolean;
}
export interface ShotInput { speaker: string; line: string; action: string; camera: string }
export interface Shot extends ShotInput {
  id: string;
  position: number;
  preview_ready: boolean;
  final_ready: boolean;
  error: string | null;
}
export interface PlatformLink {
  platform: string;
  url: string;
  clicks: number;
  signups: number;
  views: number;
  post: string;
}
export interface Episode {
  id: string;
  topic: string;
  facts: string;
  sources: { title: string; source: string; url: string }[];
  status: EpisodeStatus;
  stale: boolean;
  title: string;
  issues: { severity: "block" | "warn"; message: string; source?: string }[];
  provider: "preview" | "wan" | null;
  has_preview: boolean;
  has_final: boolean;
  video_version: string | null;
  estimated_secs: number;
  unpaid_secs: number;
  error: string | null;
  shots: Shot[];
  links: PlatformLink[];
}
export interface EpisodeList {
  episodes: EpisodeSummary[];
  balance: { jokes: Record<string, number>; warning: string | null };
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export const getAdminKey = () => localStorage.getItem(KEY_STORAGE) ?? "";
export const setAdminKey = (key: string) => localStorage.setItem(KEY_STORAGE, key);

async function request(path: string, method = "GET", body?: unknown): Promise<Response> {
  const headers: Record<string, string> = { "X-Admin-Key": getAdminKey() };
  const isForm = body instanceof FormData;
  if (body !== undefined && !isForm) headers["Content-Type"] = "application/json";
  const response = await fetch(BASE + path, {
    method,
    headers,
    body: body === undefined ? undefined : isForm ? body : JSON.stringify(body),
  });
  if (!response.ok) {
    let message = `The server answered with error ${response.status}`;
    try {
      const { detail } = await response.json();
      if (typeof detail === "string") message = detail;
      else if (Array.isArray(detail))
        message = detail.map((d) => `${d.loc?.at(-1)}: ${d.msg}`).join("; ");
    } catch {
      // Not JSON: keep the generic message
    }
    throw new ApiError(response.status, message);
  }
  return response;
}

const json = async <T,>(path: string, method?: string, body?: unknown): Promise<T> =>
  (await request(path, method, body)).json();

const form = (file: File, extra: Record<string, string> = {}) => {
  const data = new FormData();
  data.append("file", file);
  Object.entries(extra).forEach(([k, v]) => data.append(k, v));
  return data;
};

export const news = {
  countries: () => json<Country[]>("/countries"),
  shows: () => json<Show[]>("/shows"),
  saveShow: (body: ShowInput, id?: string) =>
    json<Show>(id ? `/shows/${id}` : "/shows", id ? "PUT" : "POST", body),
  uploadMusic: (id: string, file: File) =>
    json<Show>(`/shows/${id}/music`, "POST", form(file)),
  saveCharacter: (showId: string, body: CharacterInput, id?: string) =>
    json<Character>(id ? `/characters/${id}` : `/shows/${showId}/characters`, id ? "PUT" : "POST", body),
  deleteCharacter: (id: string) => request(`/characters/${id}`, "DELETE"),
  uploadPicture: (id: string, file: File) =>
    json<Character>(`/characters/${id}/image`, "POST", form(file, { is_cartoon: "true" })),

  topics: (country: string) => json<Topic[]>(`/trends/${country}`),
  refreshTopics: (country: string) =>
    json<{ task_id: string }>(`/trends/${country}/refresh`, "POST"),
  refreshStatus: (taskId: string) =>
    json<{ done: boolean; ok: boolean; sources: Record<string, string> }>(`/trends/tasks/${taskId}`),

  episodes: (showId: string) => json<EpisodeList>(`/shows/${showId}/episodes`),
  createEpisode: (
    showId: string,
    body: { topic_id?: string; topic?: string; facts?: string; target_secs: number }
  ) => json<{ id: string }>(`/shows/${showId}/episodes`, "POST", body),
  episode: (id: string) => json<Episode>(`/episodes/${id}`),
  deleteEpisode: (id: string) => request(`/episodes/${id}`, "DELETE"),
  rewrite: (id: string) => json(`/episodes/${id}/rewrite`, "POST"),
  saveShot: (episodeId: string, shotId: string, body: ShotInput) =>
    json<Episode>(`/episodes/${episodeId}/shots/${shotId}`, "PUT", body),
  deleteShot: (episodeId: string, shotId: string) =>
    json<Episode>(`/episodes/${episodeId}/shots/${shotId}`, "DELETE"),
  approve: (id: string, provider: "preview" | "wan") =>
    json(`/episodes/${id}/approve`, "POST", { provider }),
  setViews: (id: string, platform: string, views: number) =>
    json(`/episodes/${id}/views/${platform}`, "PUT", { views }),

  removeLead: (showId: string, email: string) =>
    request(`/shows/${showId}/leads?email=${encodeURIComponent(email)}`, "DELETE"),

  /** Files need the admin key header, so they are loaded as blobs. */
  file: async (path: string) => (await request(path)).blob(),
};
