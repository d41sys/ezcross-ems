const DEFAULT_API_BASE_URL = 'http://localhost:8000'
const API_VERSION_PATH = '/api/v1'

function normalizeBaseUrl(baseUrl: string): string {
  let normalized = baseUrl.trim().replace(/\/+$/, '')
  while (normalized.endsWith(API_VERSION_PATH)) {
    normalized = normalized.slice(0, -API_VERSION_PATH.length).replace(/\/+$/, '')
  }
  return normalized
}

function normalizeApiPath(path: string): string {
  const trimmed = path.trim()
  if (!trimmed) return ''
  let normalizedPath = trimmed.startsWith('/') ? trimmed : `/${trimmed}`
  while (
    normalizedPath === API_VERSION_PATH ||
    normalizedPath.startsWith(`${API_VERSION_PATH}/`) ||
    normalizedPath.startsWith(`${API_VERSION_PATH}?`) ||
    normalizedPath.startsWith(`${API_VERSION_PATH}#`)
  ) {
    normalizedPath = normalizedPath.slice(API_VERSION_PATH.length)
  }
  return normalizedPath
}

export function getServerApiBaseUrl(): string {
  const configured = process.env.API_URL?.trim()
  return configured ? configured : DEFAULT_API_BASE_URL
}

export function buildApiUrl(
  path: string,
  baseUrl = '',
): string {
  return `${normalizeBaseUrl(baseUrl)}${API_VERSION_PATH}${normalizeApiPath(path)}`
}
