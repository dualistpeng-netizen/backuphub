import axios from "axios";

const envBase = (import.meta.env.VITE_API_BASE as string | undefined)?.trim();
const fallbackBase = import.meta.env.DEV ? "http://localhost:8002" : window.location.origin;
const rawBase = envBase || fallbackBase;
const normalizedBase = rawBase.replace(/\/+$/, "");

export const apiBase = normalizedBase;
export const api = axios.create({ baseURL: normalizedBase });

export function buildApiUrl(path: string) {
  if (!path.startsWith("/")) {
    return `${normalizedBase}/${path}`;
  }
  return `${normalizedBase}${path}`;
}
