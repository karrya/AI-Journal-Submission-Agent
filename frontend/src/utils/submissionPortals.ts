import type { SubmissionPortal } from '../api/identification'

const ENDPOINT = /^(https?):\/\/([^\/?#]+)([^?#]*)(\?[^#]*)?(#.*)?$/i

export function normalizeSubmissionEndpoint(
  portal: Pick<SubmissionPortal, 'id' | 'final_url' | 'original_url'>,
): string {
  const value = (portal.final_url || portal.original_url || '').trim()
  const match = ENDPOINT.exec(value)
  if (!match) return `portal:${portal.id}`
  try {
    const parsed = new URL(value)
    if (
      !['http:', 'https:'].includes(parsed.protocol)
      || parsed.username
      || parsed.password
    ) return `portal:${portal.id}`
  } catch {
    return `portal:${portal.id}`
  }
  const [, scheme, authority, path, query = '', fragment = ''] = match
  const normalizedPath = path.replace(/\/+$/, '')
  return `${scheme.toLowerCase()}://${authority.toLowerCase()}${normalizedPath}${query}${fragment}`
}

function portalRank(portal: SubmissionPortal): [number, number, number] {
  const supported = (
    portal.support_status.toUpperCase() === 'SUPPORTED'
    && portal.adapter_support_status?.toUpperCase() === 'SUPPORTED'
  ) ? 1 : 0
  const verified = portal.verification_status.toUpperCase() === 'VERIFIED' ? 1 : 0
  const platform = portal.platform_code.toUpperCase()
  const knownPlatform = platform && platform !== 'UNKNOWN' ? 1 : 0
  return [supported, verified, knownPlatform]
}

function compareRank(left: SubmissionPortal, right: SubmissionPortal): number {
  const leftRank = portalRank(left)
  const rightRank = portalRank(right)
  for (let index = 0; index < leftRank.length; index += 1) {
    const difference = leftRank[index] - rightRank[index]
    if (difference !== 0) return difference
  }
  return 0
}

export function selectSubmissionPortals(
  portals: SubmissionPortal[],
): SubmissionPortal[] {
  const byEndpoint = new Map<string, SubmissionPortal>()
  for (const portal of portals) {
    const key = normalizeSubmissionEndpoint(portal)
    const existing = byEndpoint.get(key)
    if (!existing || compareRank(portal, existing) > 0) {
      byEndpoint.set(key, portal)
    }
  }
  return [...byEndpoint.values()]
}
