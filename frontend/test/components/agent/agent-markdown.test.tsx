import { describe, expect, it } from 'vitest'
import { render } from '@testing-library/react'
import { AgentMarkdown } from '@/components/agent/agent-markdown'

const XSS_CORPUS = [
  '<script>alert(1)</script>',
  'inline <script>alert(1)</script> text',
  '<img src=x onerror=alert(1)>',
  '![x](javascript:alert(1))',
  '[x](javascript:alert(1))',
  '[x](data:text/html,<script>alert(1)</script>)',
  '[x](JaVaScRiPt:alert(1))',
  '[x](&#106;avascript:alert(1))',
  '[x](java\tscript:alert(1))',
  '<a href=javascript:alert(1)>raw</a>',
  '<a href="javascript:alert(1)" onclick="alert(1)">raw</a>',
  '<svg onload=alert(1)></svg>',
  '<iframe src="javascript:alert(1)"></iframe>',
]

function mount(text: string): HTMLElement {
  return render(<AgentMarkdown text={text} />).container
}

describe('AgentMarkdown XSS corpus', () => {
  it.each(XSS_CORPUS)('neutralises %s', input => {
    const root = mount(input)
    expect(root.querySelector('script, img, iframe, svg, object, embed')).toBeNull()
    for (const el of root.querySelectorAll('*')) {
      for (const attr of el.attributes) expect(attr.name.startsWith('on')).toBe(false)
    }
    for (const a of root.querySelectorAll('a')) {
      expect(a.getAttribute('href') ?? '').toMatch(/^(https?:|mailto:|[^:]*$)/i)
    }
  })
})

describe('AgentMarkdown rendering', () => {
  it('renders safe links with noopener and new tab', () => {
    const root = mount('[docs](https://example.com) [rel](./a/b) [mail](mailto:a@b.c)')
    const links = [...root.querySelectorAll('a')]
    expect(links.map(a => a.getAttribute('href'))).toEqual(['https://example.com', './a/b', 'mailto:a@b.c'])
    for (const a of links) {
      expect(a.getAttribute('rel')).toBe('noopener noreferrer')
      expect(a.getAttribute('target')).toBe('_blank')
    }
  })

  it('renders GFM tables', () => {
    const root = mount('| Asset | kW |\n| --- | ---: |\n| PV | 12 |\n| BESS | 5 |')
    expect(root.querySelectorAll('th')).toHaveLength(2)
    expect(root.querySelectorAll('tbody tr')).toHaveLength(2)
    expect(root.querySelector('td')?.textContent).toBe('PV')
  })

  it('escapes code fences', () => {
    const root = mount('```html\n<script>x</script>\n```')
    expect(root.querySelector('pre code')?.textContent).toContain('<script>x</script>')
    expect(root.querySelector('script')).toBeNull()
  })
})

describe('AgentMarkdown while the reply streams', () => {
  const FINAL = [
    '# Plan',
    '',
    'First paragraph with **bold** and [link](https://x.y).',
    '',
    '- one',
    '- two',
    '',
    '| a | b |',
    '| - | - |',
    '| 1 | 2 |',
    '',
    '```py',
    'print(1)',
    '',
    'print(2)',
    '```',
    '',
    'Tail <b>raw</b> text.',
  ].join('\n')

  const words = (text: string) => text.match(/\S+\s*/g)!

  it('ends as the finished text, without replacing its words', () => {
    const markup = (root: HTMLElement) => root.innerHTML.replaceAll(/<span>([^<]*)<\/span>/g, '$1')
    const { container, rerender } = render(<AgentMarkdown streaming text="" />)
    let shown = ''
    for (const word of words(FINAL)) rerender(<AgentMarkdown streaming text={(shown += word)} />)
    const word = container.querySelector('p span')!.firstChild!
    rerender(<AgentMarkdown text={FINAL} />)
    expect(word.isConnected).toBe(true)
    expect(container.querySelector('.agent-word')).toBeNull()
    expect(markup(container)).toBe(markup(mount(FINAL)))
  })

  it('never replaces or changes an element that is already drawn', () => {
    const { container, rerender } = render(<AgentMarkdown streaming text="" />)
    let shown = ''
    const drawn = new Map<Element, string>()
    for (const word of words(FINAL)) {
      rerender(<AgentMarkdown streaming text={(shown += word)} />)
      for (const [element, text] of drawn) {
        expect(container.contains(element), `${text} left the page`).toBe(true)
        expect(element.textContent).toBe(text)
      }
      for (const element of container.querySelectorAll('span, th, td')) drawn.set(element, element.textContent)
    }
    expect(drawn.size).toBeGreaterThan(10)
  })

  it('grows a table by whole rows and never moves its columns', () => {
    const table = '| Period | Demand |\n| - | - |\n| 00:00 | 2.1 |\n| 17:00 | 11.9 kW, the highest |\n'
    const { container, rerender } = render(<AgentMarkdown streaming text="" />)
    const seen: { rows: number; columns: string }[] = []
    for (let i = 1; i <= table.length; i++) {
      rerender(<AgentMarkdown streaming text={table.slice(0, i)} />)
      const rows = container.querySelectorAll('tbody tr').length
      const columns = [...container.querySelectorAll('col')].map(col => col.style.width).join()
      if (!container.querySelector('table')) expect(container.textContent).toBe('')
      else seen.push({ rows, columns })
      for (const row of container.querySelectorAll('tbody tr')) expect(row.lastElementChild?.textContent).toMatch(/^(2\.1|11\.9 kW, the highest)$/)
    }
    expect(new Set(seen.map(({ columns }) => columns)).size).toBe(1)
    expect(seen.at(-1)?.rows).toBe(2)
  })
})
