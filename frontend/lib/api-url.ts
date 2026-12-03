const DEFAULT_API_BASE_URL = 'http://localhost:8000'
const API_VERSION_PATH = '/api/v1'

function normalizeBaseUrl(baseUrl: string): string {
  let normalized = baseUrl.trim().replace(/\/+$/, '')
  while (normalized.endsWith(API_VERSION_PATH)) {
    normalized = normalized.slice(0, -API_VERSION_PATH.length)
  }
  return normalized
}

function normalizeApiPath(path: string): string {
  const normalizedPath = path.startsWith('/') ? path : `/${path}`
  if (normalizedPath === API_VERSION_PATH) return ''
  return normalizedPath.startsWith(`${API_VERSION_PATH}/`)
    ? normalizedPath.slice(API_VERSION_PATH.length)
    : normalizedPath
}

export function getServerApiBaseUrl(): string {
  return process.env.API_URL ?? DEFAULT_API_BASE_URL
}

export function buildApiUrl(
  path: string,
  baseUrl = '',
): string {
  return `${normalizeBaseUrl(baseUrl)}${API_VERSION_PATH}${normalizeApiPath(path)}`
}
