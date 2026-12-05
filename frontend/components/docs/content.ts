import {
  BookOpen,
  Cpu,
  FileCode,
  FileText,
  Layers,
  ListChecks,
  Scale,
  ShieldCheck,
  type LucideIcon,
} from '@/components/ui/solar-icons'
import type { AccordionItemData, BadgeVariant } from '@/components/ui'

/** Static copy for the Docs page (no API): design-system guidance plus the EU AI Act compliance reference. */

const DOC_TABS = ['guidance', 'examples', 'references', 'compliance'] as const
export type DocTab = (typeof DOC_TABS)[number]

export function isDocTab(value: unknown): value is DocTab {
  return typeof value === 'string' && (DOC_TABS as readonly string[]).includes(value)
}

export const DOCUMENT_FAQ: AccordionItemData[] = [
  {
    title: 'When should a page use the document archetype?',
    content:
      'Use it for structured knowledge, implementation guidance, onboarding, and help content where readability, hierarchy, and embedded references matter more than operational density.',
  },
  {
    title: 'What keeps it different from a dashboard?',
    content:
      'Document pages keep content-first rhythm, narrower reading widths, and long-form guidance surfaces. Dashboard pages optimize for scanning and fast action routing instead.',
  },
  {
    title: 'How are headings scaled?',
    content:
      'Through Text variants: title for the page, heading for sections, subheading for sub-sections, body for prose. Never raw heading tags.',
  },
]

/** Contents-rail groups: each section anchor (`id`) lives in the tab named by its group. */
export const TOC_GROUPS: { tab: DocTab; title: string; sections: { id: string; title: string; icon: LucideIcon }[] }[] = [
  {
    tab: 'guidance',
    title: 'Design system',
    sections: [
      { id: 'doc-foundations', title: 'Foundations', icon: BookOpen },
      { id: 'doc-archetypes', title: 'Page archetypes', icon: Layers },
      { id: 'doc-rules', title: 'Enforcement rules', icon: ShieldCheck },
      { id: 'doc-reference', title: 'Reference implementation', icon: FileCode },
    ],
  },
  {
    tab: 'compliance',
    title: 'EU AI Act compliance',
    sections: [
      { id: 'compliance-classification', title: 'System classification', icon: Scale },
      { id: 'compliance-requirements', title: 'Article requirements', icon: ListChecks },
      { id: 'compliance-documentation', title: 'Documentation & reports', icon: FileText },
      { id: 'compliance-algorithms', title: 'AI algorithms', icon: Cpu },
    ],
  },
]

export const ARCHETYPES: { label: string; badge: BadgeVariant; body: string }[] = [
  { label: 'Document', badge: 'brand', body: 'Guidelines, onboarding, specs and methodology.' },
  { label: 'Dashboard', badge: 'info', body: 'Dense operational KPIs, workbenches and tables.' },
  { label: 'Canvas', badge: 'warning', body: 'Energy-flow diagrams, node editors and simulation.' },
]

export const ENFORCEMENT_RULES: { rule: string; keys: string[] }[] = [
  { rule: 'Open the command palette to jump between pages', keys: ['⌘', 'K'] },
  { rule: 'Search inside the current document', keys: ['⌘', 'F'] },
  { rule: 'Close a dialog or sheet without saving', keys: ['Esc'] },
]

export const CONFORMANCE_ROWS = [
  { need: 'Callouts', use: 'Alert', avoid: 'Custom coloured boxes or border-left panels' },
  { need: 'Headings and prose', use: 'Text variants', avoid: 'Raw heading, paragraph and span tags' },
  { need: 'Code and shortcuts', use: 'CodeBlock, Kbd', avoid: 'Unstyled pre blocks or hand-drawn keys' },
  { need: 'Examples', use: 'Real DS primitives', avoid: 'Lookalike placeholders' },
  { need: 'Section switching', use: 'Tabs or a contents rail', avoid: 'Loose anchor sprawl' },
  { need: 'Option switches', use: 'ToggleGroup', avoid: 'Rows of aria-pressed buttons' },
]

export const SAMPLE_CODE = `import { PageHeader, Text, Alert } from '@/components/ui'

export function GuidancePage() {
  return (
    <div className="mx-auto max-w-6xl px-6 py-8">
      <PageHeader
        eyebrow="Standards"
        title="Energy system topology"
        description="How grid, PV, BESS and heat nodes compose."
      />
      <div className="max-w-[70ch] space-y-4">
        <Text leading="relaxed">Lead with the decision, then show it.</Text>
        <Alert variant="info" title="Keep prose narrow" />
      </div>
    </div>
  )
}`

export type ComplianceStatus = 'completed' | 'in-progress' | 'planned'

export const COMPLIANCE_STATUS_ORDER: readonly ComplianceStatus[] = ['completed', 'in-progress', 'planned']

export const COMPLIANCE_ARTICLES: ReadonlyArray<{ article: string; title: string; status: ComplianceStatus }> = [
  { article: 'Article 9', title: 'Risk Management System', status: 'completed' },
  { article: 'Article 10', title: 'Training Data Quality', status: 'completed' },
  { article: 'Article 11', title: 'Technical Documentation', status: 'completed' },
  { article: 'Article 13', title: 'Transparency & Information', status: 'completed' },
  { article: 'Article 14', title: 'Human Oversight', status: 'completed' },
  { article: 'Article 15', title: 'Accuracy & Robustness', status: 'in-progress' },
]

export const DOCUMENTATION_LINKS = [
  {
    title: 'Technical Documentation',
    article: 'Article 11',
    description: 'Technical documentation for all AI algorithms.',
    href: '/docs/compliance/EU_AI_ACT_TECHNICAL_DOCUMENTATION.md',
  },
  {
    title: 'Risk Assessment',
    article: 'Article 9',
    description: 'Risk management system and identified risks.',
    href: '/docs/compliance/EU_AI_ACT_RISK_ASSESSMENT.md',
  },
  {
    title: 'Conformity Checklist',
    article: 'Articles 8–15',
    description: 'Conformity assessment checklist.',
    href: '/docs/compliance/conformity-checklist.md',
  },
] as const

export const AI_ALGORITHMS = [
  {
    name: 'SAC (Soft Actor-Critic)',
    type: 'Deep Reinforcement Learning',
    explainability: 'SHAP feature importance + decision tree rule extraction',
    humanOversight: 'Manual override available on all decisions',
  },
  {
    name: 'PPO (Proximal Policy Optimization)',
    type: 'Deep Reinforcement Learning',
    explainability: 'SHAP feature importance + decision tree rule extraction',
    humanOversight: 'Manual override available on all decisions',
  },
  {
    name: 'QMIX (Multi-Agent RL)',
    type: 'Multi-Agent Reinforcement Learning',
    explainability: 'Per-agent SHAP + attention visualisation',
    humanOversight: 'Manual override available on all decisions',
  },
  {
    name: 'Hybrid MILP',
    type: 'XGBoost + MILP Optimisation',
    explainability: 'Warm-start visualisation + convergence charts',
    humanOversight: 'Manual override available on all decisions',
  },
] as const

export const SYSTEM_CLASSIFICATION = [
  { label: 'Category', value: 'Annex III, Point 2 — Critical Infrastructure' },
  { label: 'Sector', value: 'Energy Grid Management' },
] as const
