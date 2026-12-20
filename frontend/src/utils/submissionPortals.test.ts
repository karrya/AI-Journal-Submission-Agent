import type { SubmissionPortal } from '../api/identification'
import { normalizeSubmissionEndpoint, selectSubmissionPortals } from './submissionPortals'

function portal(overrides: Partial<SubmissionPortal> = {}): SubmissionPortal {
  return {
    id: 'portal-1',
    journal_id: 'journal-1',
    original_url: 'https://journal.example/submit',
    final_url: 'https://journal.example/submit',
    redirect_chain: [],
    verification_status: 'VERIFIED',
    access_status: 'ACCESSIBLE',
    platform_code: 'EDITORIAL_MANAGER',
    adapter_code: 'EDITORIAL_MANAGER',
    adapter_name: 'Editorial Manager',
    adapter_version: '1.0.0',
    adapter_support_status: 'SUPPORTED',
    adapter_allowed_domains: ['journal.example'],
    adapter_last_verified_at: null,
    support_status: 'SUPPORTED',
    confidence: 1,
    evidence_summary: [],
    ...overrides,
  }
}

describe('submission portal selection', () => {
  it.each([
    ['HTTPS://JOURNAL.example/submit/', 'https://journal.example/submit'],
    ['https://journal.example/Submit?mode=New', 'https://journal.example/Submit?mode=New'],
    ['https://journal.example/submit?mode=A', 'https://journal.example/submit?mode=A'],
  ])('normalizes only scheme, host and trailing path slash', (value, expected) => {
    expect(normalizeSubmissionEndpoint(portal({ final_url: value }))).toBe(expected)
  })

  it('keeps invalid URLs isolated by portal id', () => {
    expect(normalizeSubmissionEndpoint(portal({ id: 'broken', final_url: 'not a URL' })))
      .toBe('portal:broken')
  })

  it('does not merge case-sensitive paths or different queries', () => {
    const items = [
      portal({ id: 'upper', final_url: 'https://journal.example/Submit' }),
      portal({ id: 'lower', final_url: 'https://journal.example/submit' }),
      portal({ id: 'query', final_url: 'https://journal.example/submit?mode=new' }),
    ]

    expect(selectSubmissionPortals(items).map((item) => item.id)).toEqual([
      'upper', 'lower', 'query',
    ])
  })

  it('prefers supported, then verified, then known platform and keeps ties stable', () => {
    const items = [
      portal({
        id: 'verified-manual',
        verification_status: 'VERIFIED',
        support_status: 'MANUAL_ONLY',
        adapter_support_status: 'UNSUPPORTED',
      }),
      portal({
        id: 'supported',
        verification_status: 'UNVERIFIED',
        support_status: 'SUPPORTED',
        adapter_support_status: 'SUPPORTED',
      }),
    ]

    expect(selectSubmissionPortals(items).map((item) => item.id)).toEqual(['supported'])
    expect(selectSubmissionPortals([items[0], { ...items[0], id: 'tie' }])[0].id)
      .toBe('verified-manual')
    expect(items.map((item) => item.id)).toEqual(['verified-manual', 'supported'])
  })
})
