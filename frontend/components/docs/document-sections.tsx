import type { ReactNode } from 'react'
import {
  Accordion,
  Alert,
  Badge,
  Card,
  CardContent,
  CardDescription,
  CardEyebrow,
  CardHeader,
  CodeBlock,
  Kbd,
  KbdGroup,
  Separator,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
} from '@/components/ui'
import {
  ARCHETYPES,
  CONFORMANCE_ROWS,
  DOCUMENT_FAQ,
  ENFORCEMENT_RULES,
  SAMPLE_CODE,
} from './content'

function SectionHeading({ title, description }: { title: string; description: string }) {
  return (
    <div className="flex flex-col gap-1">
      <Text as="h2" variant="heading" leading="snug">
        {title}
      </Text>
      <Text size="sm" tone="soft" leading="relaxed">
        {description}
      </Text>
    </div>
  )
}

/** Anchored docs section (target of the contents rail): heading, optional 70ch intro, then content. */
export function DocSection({
  id,
  title,
  intro,
  children,
}: {
  id: string
  title: string
  intro?: ReactNode
  children?: ReactNode
}) {
  return (
    <section id={id} aria-labelledby={`${id}-title`} className="flex min-w-0 scroll-mt-6 flex-col gap-4">
      <Text id={`${id}-title`} as="h2" variant="heading" leading="snug">
        {title}
      </Text>
      {intro ? (
        <Text leading="relaxed" tone="soft" className="max-w-[70ch]">
          {intro}
        </Text>
      ) : null}
      {children}
    </section>
  )
}

/** Guidance tab: the anchored design-system sections listed in the contents rail (ids from `TOC_GROUPS`). */
export function DocumentGuidance() {
  return (
    <>
      <Alert
        variant="info"
        title="Reference-first layout"
        description="Lead with context, keep examples close to the guidance, and use DS feedback surfaces for callouts instead of custom colour boxes."
      />

      <DocSection id="doc-foundations" title="Foundations">
        <div className="flex max-w-[70ch] flex-col gap-4">
          <Text leading="relaxed" tone="soft">
            Document pages are the shared reference surface for design-system rules, page composition guidance
            and onboarding material. Unlike dense operational dashboards, they optimise for continuous reading
            and embedded references.
          </Text>
          <Text leading="relaxed" tone="soft">
            Keep prose around 70 characters per line. Wider columns make the eye lose its place when it returns
            to the start of the next line.
          </Text>
        </div>
        <div className="grid gap-4 md:grid-cols-2">
          <Card>
            <CardHeader>
              <CardEyebrow>Line length</CardEyebrow>
              <CardDescription>Cap prose at ~70ch; let tables, code and figures use the full column.</CardDescription>
            </CardHeader>
          </Card>
          <Card>
            <CardHeader>
              <CardEyebrow>Hierarchy</CardEyebrow>
              <CardDescription>Badges, tables, tabs and callouts split content into skim-friendly layers.</CardDescription>
            </CardHeader>
          </Card>
        </div>
      </DocSection>

      <Separator />

      <DocSection
        id="doc-archetypes"
        title="Page archetypes"
        intro="Every product surface belongs to one of three archetypes. Pick the archetype before picking components."
      >
        <ul className="flex max-w-[70ch] flex-col gap-3">
          {ARCHETYPES.map((archetype) => (
            <li key={archetype.label} className="flex items-baseline gap-3">
              <Badge variant={archetype.badge} size="sm" className="w-24 shrink-0 justify-center">
                {archetype.label}
              </Badge>
              <Text size="sm" tone="soft" leading="relaxed">
                {archetype.body}
              </Text>
            </li>
          ))}
        </ul>
      </DocSection>

      <Separator />

      <DocSection
        id="doc-rules"
        title="Enforcement rules"
        intro="Document the keyboard path next to the rule it supports. Shortcuts render with Kbd so they read as keys, not as code."
      >
        <Card>
          <CardContent className="flex flex-col gap-3 pt-5">
            {ENFORCEMENT_RULES.map((item, index) => (
              <div key={item.rule} className="flex flex-col gap-3">
                {index > 0 && <Separator />}
                <div className="flex items-center justify-between gap-4">
                  <Text size="sm" className="min-w-0">
                    {item.rule}
                  </Text>
                  <KbdGroup className="shrink-0">
                    {item.keys.map((key) => (
                      <Kbd key={key}>{key}</Kbd>
                    ))}
                  </KbdGroup>
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      </DocSection>

      <Separator />

      <DocSection
        id="doc-reference"
        title="Reference implementation"
        intro="A document page composes PageHeader, narrow prose and DS callouts, all imported from the barrel."
      >
        <CodeBlock language="tsx" filename="guidance-page.tsx" code={SAMPLE_CODE} />
      </DocSection>
    </>
  )
}

/** Examples tab: which DS primitive answers each need, and what to avoid. */
export function DocumentExamples() {
  return (
    <>
      <SectionHeading
        title="Reference examples"
        description="Which DS primitive answers each need, and what to avoid."
      />
      <Table framed>
        <TableHeader>
          <TableRow>
            <TableHead>Need</TableHead>
            <TableHead>Use</TableHead>
            <TableHead>Avoid</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {CONFORMANCE_ROWS.map((row) => (
            <TableRow key={row.need}>
              <TableCell>
                <Text as="span" variant="inherit" weight="medium">{row.need}</Text>
              </TableCell>
              <TableCell>
                <Text as="span" variant="inherit" tone="brand">{row.use}</Text>
              </TableCell>
              <TableCell wrap>
                <Text as="span" variant="inherit" tone="soft">{row.avoid}</Text>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </>
  )
}

/** References tab: FAQ accordion. */
export function DocumentReferences() {
  return (
    <>
      <SectionHeading
        title="Frequently asked"
        description="Common questions about composing knowledge pages."
      />
      <Accordion items={DOCUMENT_FAQ} variant="bordered" />
    </>
  )
}
