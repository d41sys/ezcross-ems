import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import {
  ComplianceDashboard,
  buildCompliancePrintHtml,
  escapeHtml,
} from '@/components/optimization/compliance-dashboard'
import * as complianceApi from '@/lib/api/compliance'

const mockReport = {
  report_id: 'rpt-001',
  simulation_id: 1,
  generated_at: '2026-01-01T00:00:00Z',
  algorithm_summary: {
    algorithm_used: 'SAC',
    algorithm_type: 'deep_rl',
    objective: 'minimize_cost',
    total_cost_eur: 100.5,
    solve_time_s: 2.5,
    violations: 0,
    status: 'optimal',
  },
  shap_summary: {
    available: true,
    top_features: [
      { name: 'battery_capacity', shap_value: 0.25 },
      { name: 'price_signal', shap_value: -0.10 },
    ],
    disclaimer: 'Importance shows correlation, not causation',
    method: 'TreeExplainer',
  },
  extracted_rules: {
    available: true,
    rules: [
      { if: 'price > 0.25', then: 'discharge', confidence: 0.92 },
    ],
    total_rules: 1,
    fidelity_score: 0.92,
  },
  override_history: {
    available: true,
    total_overrides: 0,
    overrides: [],
    human_oversight_active: true,
  },
  compliance_checklist: {
    regulation: 'EU AI Act',
    risk_category: 'High-risk',
    checks: [
      { requirement: 'Technical documentation', status: 'completed', details: 'Complete' },
      { requirement: 'Human oversight', status: 'completed', details: 'Override button available' },
    ],
    certification_status: 'pending',
    last_review_date: '2026-01-01',
  },
}

const mockChecklist = {
  regulation: 'EU AI Act',
  risk_category: 'High-risk',
  checks: [
    { requirement: 'Technical documentation', status: 'completed', details: 'Complete' },
    { requirement: 'Human oversight', status: 'completed', details: 'Override button available' },
  ],
  certification_status: 'pending',
  last_review_date: '2026-01-01',
}

vi.mock('@/lib/api/compliance', () => ({
  getComplianceReport: vi.fn(),
  getComplianceChecklist: vi.fn(),
}))

describe('ComplianceDashboard', () => {
  const defaultProps = {
    simulationId: 1
  }

  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(complianceApi.getComplianceReport).mockResolvedValue(mockReport)
    vi.mocked(complianceApi.getComplianceChecklist).mockResolvedValue(mockChecklist)
  })

  it('renders the dashboard', () => {
    const { container } = render(<ComplianceDashboard {...defaultProps} />)
    expect(container).toBeTruthy()
  })

  it('displays loading state initially', () => {
    render(<ComplianceDashboard {...defaultProps} />)
    expect(screen.getByRole('status')).toBeInTheDocument()
  })

  it('shows compliance report after loading', async () => {
    render(<ComplianceDashboard {...defaultProps} />)
    await waitFor(() => {
      expect(screen.getByText(/eu ai act compliance report/i)).toBeInTheDocument()
    })
  })

  it('displays algorithm summary', async () => {
    render(<ComplianceDashboard {...defaultProps} />)
    await waitFor(() => {
      // Check for algorithm summary section header instead of specific algorithm name
      expect(screen.getByText(/algorithm summary/i)).toBeInTheDocument()
    }, { timeout: 3000 })
  })

  it('shows a bare dash, without a unit, when cost and solve time were not recorded', async () => {
    vi.mocked(complianceApi.getComplianceReport).mockResolvedValue({
      ...mockReport,
      algorithm_summary: { ...mockReport.algorithm_summary, total_cost_eur: null, solve_time_s: null },
    })
    render(<ComplianceDashboard {...defaultProps} />)
    const cost = await screen.findByText('Total cost')
    const time = screen.getByText('Solve time')
    expect(cost.nextElementSibling?.textContent).toBe('—')
    expect(time.nextElementSibling?.textContent).toBe('—')
  })

  it('shows compliance checklist', async () => {
    render(<ComplianceDashboard {...defaultProps} />)
    await waitFor(() => {
      expect(screen.getByText(/technical documentation/i)).toBeInTheDocument()
    })
  })

  it('opens a hardened print window with opener nulled and escaped HTML on PDF download', async () => {
    const fakeWindow = {
      opener: {} as Window | null,
      document: {
        write: vi.fn(),
        close: vi.fn(),
      },
      print: vi.fn(),
    }
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(fakeWindow as unknown as Window)
    vi.mocked(complianceApi.getComplianceReport).mockResolvedValue({
      ...mockReport,
      algorithm_summary: {
        ...mockReport.algorithm_summary,
        algorithm_used: '<script>alert(1)</script>',
      },
    })

    render(<ComplianceDashboard {...defaultProps} />)
    fireEvent.click(await screen.findByRole('button', { name: /download pdf report/i }))

    expect(openSpy).toHaveBeenCalledWith('', '_blank')
    expect(fakeWindow.opener).toBeNull()
    expect(fakeWindow.document.write).toHaveBeenCalledTimes(1)
    const writtenHtml = String(fakeWindow.document.write.mock.calls[0]?.[0])
    expect(writtenHtml).not.toContain('<script>')
    expect(writtenHtml).toContain('&lt;script&gt;alert(1)&lt;/script&gt;')
    expect(fakeWindow.document.close).toHaveBeenCalledTimes(1)
    expect(fakeWindow.print).toHaveBeenCalledTimes(1)
    openSpy.mockRestore()
  })
})

describe('escapeHtml and buildCompliancePrintHtml', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('escapes HTML special characters cleanly', () => {
    expect(escapeHtml(`<script>alert("x" & 'y')</script>`)).toBe(
      '&lt;script&gt;alert(&quot;x&quot; &amp; &#39;y&#39;)&lt;/script&gt;',
    )
    expect(escapeHtml(null)).toBe('')
    expect(escapeHtml(undefined)).toBe('')
    expect(escapeHtml(42)).toBe('42')
  })

  it('escapes malicious payloads in every interpolated field and avoids hardcoded #333', () => {
    const xssReport: complianceApi.ComplianceReport = {
      ...mockReport,
      algorithm_summary: {
        ...mockReport.algorithm_summary,
        algorithm_used: '<script>alert(1)</script>',
        status: '<img src=x onerror="alert(2)">',
      },
      extracted_rules: {
        available: true,
        rules: [
          {
            if: `price > 0.25 & <script>evil()</script>`,
            then: `<img src=x onerror='steal()'> "charge"`,
            confidence: 0.91,
          },
        ],
        total_rules: 1,
        fidelity_score: 0.91,
      },
      override_history: {
        available: true,
        total_overrides: 1,
        overrides: [
          {
            timestamp: '2026-01-01<script>t()</script>',
            original_decision: 'charge',
            reason: `<img src=x onerror="alert('override')"> & operator note`,
          },
        ],
        human_oversight_active: true,
      },
    }

    const html = buildCompliancePrintHtml(xssReport, `1"><script>id()</script>`)

    expect(html).not.toContain('<script>')
    expect(html).not.toContain('<img ')
    expect(html).not.toContain('#333')
    expect(html).toContain('border-bottom:2px solid currentColor')
    expect(html).toContain('1&quot;&gt;&lt;script&gt;id()&lt;/script&gt;')
    expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;')
    expect(html).toContain('&lt;img src=x onerror=&quot;alert(2)&quot;&gt;')
    expect(html).toContain('price &gt; 0.25 &amp; &lt;script&gt;evil()&lt;/script&gt;')
    expect(html).toContain('&lt;img src=x onerror=&#39;steal()&#39;&gt; &quot;charge&quot;')
    expect(html).toContain('2026-01-01&lt;script&gt;t()&lt;/script&gt;')
    expect(html).toContain('&lt;img src=x onerror=&quot;alert(&#39;override&#39;)&quot;&gt; &amp; operator note')
  })
})
