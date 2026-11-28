import { describe, expect, it } from 'vitest'
import { render } from '@testing-library/react'
import {
  AgentMarkdown,
  StreamingAgentMarkdown,
  renderAgentMarkdown,
  renderStreamingMarkdown,
  type FrozenMarkdownPrefix,
} from '@/components/agent/agent-markdown'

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

describe('StreamingAgentMarkdown', () => {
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

  it('matches the non-streaming render at every prefix', () => {
    let prefix: FrozenMarkdownPrefix = { source: '', html: '' }
    for (let i = 1; i <= FINAL.length; i++) {
      const slice = FINAL.slice(0, i)
      const out = renderStreamingMarkdown(slice, prefix)
      prefix = out.prefix
      expect(out.html).toBe(renderAgentMarkdown(slice))
    }
    expect(prefix.source.length).toBeGreaterThan(0)
  })

  it('renders the same DOM as AgentMarkdown for the final text', () => {
    const { container, rerender } = render(<StreamingAgentMarkdown text={FINAL.slice(0, 20)} />)
    rerender(<StreamingAgentMarkdown text={FINAL.slice(0, 80)} />)
    rerender(<StreamingAgentMarkdown text={FINAL} />)
    expect(container.innerHTML).toBe(mount(FINAL).innerHTML)
  })
})
