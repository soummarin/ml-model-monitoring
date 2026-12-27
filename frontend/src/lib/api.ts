const TOKEN = "modelpulse.token";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly details?: unknown,
  ) {
    super(message);
  }
}

// Session storage: the token is gone when the tab closes and never sent automatically.
export const session = {
  get: () => sessionStorage.getItem(TOKEN),
  set: (t: string) => sessionStorage.setItem(TOKEN, t),
  clear: () => sessionStorage.removeItem(TOKEN),
};

type Query = Record<string, string | number | boolean | undefined | null>;

export function url(path: string, query: Query = {}) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) if (v != null && v !== "") q.set(k, String(v));
  return `/api/v1${path}${q.size ? `?${q}` : ""}`;
}

async function request(method: string, target: string, body?: unknown): Promise<Response> {
  const headers: Record<string, string> = {};
  const token = session.get();
  if (token) headers.Authorization = `Bearer ${token}`;
  let payload: BodyInit | undefined;
  if (body instanceof FormData || body instanceof URLSearchParams) payload = body;
  else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  let r: Response;
  try {
    r = await fetch(target, { method, headers, body: payload });
  } catch {
    throw new ApiError(0, "The server could not be reached. Check that the API is running.");
  }
  if (!r.ok) {
    const error = (await r.json().catch(() => null))?.error;
    if (r.status === 401 && token) {
      session.clear();
      window.dispatchEvent(new Event("modelpulse:signed-out"));
    }
    throw new ApiError(r.status, error?.message ?? `Request failed (${r.status}).`, error?.details);
  }
  return r;
}

export const api = {
  get: async <T>(path: string, query?: Query) =>
    (await (await request("GET", url(path, query))).json()) as T,
  text: async (path: string) => (await request("GET", url(path))).text(),
  post: async <T>(path: string, body: unknown = {}) =>
    (await (await request("POST", url(path), body)).json()) as T,
  put: async <T>(path: string, body: unknown) =>
    (await (await request("PUT", url(path), body)).json()) as T,
  patch: async <T>(path: string, body: unknown) =>
    (await (await request("PATCH", url(path), body)).json()) as T,
  delete: async <T>(path: string) => (await (await request("DELETE", url(path))).json()) as T,
};
