---
date: 2026-03-12
type: atom
growth-level: Atom
source-note: "[[Inbox/AI UIUX Design]]"
tags: [atom, ai-tools, ui-design, vibe-coding, learning]
Updated: 2026-03-12
---

# AI-Generated UI Quality Requires Structured Human Input

## Core Insight

AI has no aesthetic sense — it statistically averages patterns from the internet. A bad-looking vibe-coded site is not AI failing; it is you letting AI decide too much. The fix is not prompting harder — it is providing more structured, specific input.

> "Web không xấu vì AI build dở. Web xấu vì mình để AI tự quyết định quá nhiều."
> (The web isn't ugly because AI builds poorly. It's ugly because you let AI decide too much.)

---

## The 4D Framework

A framework for evaluating and building UI progressively:

| Level | Vietnamese | Meaning | How to Achieve |
|-------|-----------|---------|----------------|
| 1 | **ĐẸP** | Beautiful | Visual aesthetics — style, color, typography |
| 2 | **ĐÚNG** | Correct | UX, layout, design system compliance |
| 3 | **ĐÃ** | Satisfying | Micro-animations, interactions, tactile feel |
| 4 | **ĐỈNH** | Elite | Storytelling — parallax, narrative, brand soul |

Each level builds on the previous. Beautiful but wrong UX is unusable. Beautiful and correct but static feels flat. All three without story feels generic.

---

## Strategy 1: Prompt with Visual References

Do not describe style in words ("modern, clean, minimal"). AI will produce generic results.

Instead:
- Provide screenshot references for layout, spacing, card style, dashboard style
- Specify: "Build according to this structure, keep 80% of the layout, change colors to my brand"
- Sources for refs: Dribbble, Mobbin, Behance, Muzli, SaaS landing pages
- **Tool:** Google Stitch — generates high-quality UI, exports to Figma/PNG/code

When you give a ref, AI **recreates**, not imagines. Output quality jumps significantly.

---

## Strategy 2: Use UI Component Libraries ("Menu UI")

Let AI generate from scratch only as a last resort. Instead, pick pre-built components from libraries and feed them into AI tools.

Key libraries:
| Library | Best For | Platform |
|---------|---------|---------|
| [MagicUI](https://magicui.design/) | Animated components | V0 |
| [21st.dev](https://21st.dev/) | Components + animations | Lovable, others |
| [ApexCharts](https://apexcharts.com/) | Pre-configured charts | Any |
| [Phosphor Icons](https://phosphoricons.com/) | Consistent icon system | Any |

**Why this beats screenshot prompting:** Screenshots cannot transfer animations or interaction states. Libraries give you the component AND its behavior.

Workflow example:
> Instead of "create a beautiful chart", pick a chart from ApexCharts → copy config → tell AI to build using exactly this structure.

---

## Strategy 3: Build Aesthetic Taste Deliberately

AI averages internet taste. To produce above-average output, raise your own aesthetic standard first.

**Step 1 — Exposure:** Browse Dribbble, Mobbin, Behance sorted by popularity. Screenshot what you like.

**Step 2 — Analysis:** Send screenshots to an AI (Claude, Gemini, ChatGPT) and ask:
- "What design style is this?" (Learn keywords: Memphis, Glassmorphism, Neobrutalism, Liquid Glass...)
- "What elements create this look?" (layout, typography, color palette, spacing)
- "Critique this design honestly"

**Step 3 — Layout vocabulary:** Ask AI specifically about layout names, when they're used, mobile vs web patterns.

**Step 4 — Design systems:** Search `Figma Design System + <style>`, study what components are included and how they're arranged.

Choose one style you like and commit to it for your project.

---

## Strategy 4: Animations for the "Satisfying" Feel

Micro-animations elevate a static design to something that feels polished.

Basic animation prompt template:
```
Add fade, scale, and slide animations with sequence timing,
duration 0.6s, ease-out, stagger delay 0.1s
```

Animation types to know:
- **Basic:** fade, slide, scale
- **Sequence:** each element animates separately with 0.1s stagger delay
- **Timing functions:** ease-out (natural), spring (bouncy)

Reference: [easings.net](https://easings.net/) for easing types (EaseIn, EaseOut, Elastic, Circ, Back...)

---

## Strategy 5: Parallel Agent Variation Testing (Claude Code)

Use Claude Code's parallel subagents to generate multiple design variations simultaneously:

```
Start 3 parallel agents to implement variations of the to-do app UI
```

Result: three agents build concurrently — e.g., Minimalist / Modern / Liquid Glass.

**Extract Design System command:**
```markdown
# Extract Design System
Analyze the provided UI image and extract:
- Color patterns
- Typography
- Layout principles
- Component styles
Save as design-system.json in prd folder
```

**Iterate Design command:**
```markdown
# Iterate Design
Spin up 3-5 sub-agents to implement same UI in different styles:
- Read design-system.json from prd folder
- Create variations in ui-iterations/ui1, ui2, ui3...
- Each should be single HTML file with inline CSS
```

**Git Worktrees** can isolate each variation in its own branch checkout.

---

## Strategy 6: Add Real Images via MCP Servers

AI-generated UIs universally lack real images, so they all look similar. Fix with:

| MCP Server | Purpose |
|-----------|---------|
| [Chrome MCP](https://github.com/hangwin/mcp-chrome) | Browse Dribbble/Mobbin, validate UI with screenshots |
| [Figma MCP](https://github.com/GLips/Figma-Context-MCP) | Code from existing Figma designs |
| [Freepik MCP](https://github.com/freepik-company/freepik-mcp) | Pull stock assets directly |
| [ChatGPT-Image MCP](https://github.com/SureScaleAI/openai-gpt-image-mcp) | AI image generation in workflow |
| [gallery-dl](https://github.com/mikf/gallery-dl) | Bash-based image scraper (Dribbble etc.) |

---

## Deployment Workflow

1. **Sketch** concept on paper → photograph → upload to AI
2. **Generate variations** via parallel agents or Gemini Canvas
3. **Select** preferred style
4. **Extract** design system → `./docs/design-system.json`
5. **Document** as guideline → `./docs/design-guideline.md`
6. **Create storytelling layout** → `./docs/design-story.md`
7. **Add to CLAUDE.md** — instruct AI to read guideline before implementing UI
8. **Create `/ui` command** for consistent enforcement:

```markdown
# ui.md
---
description: Create a component based on the guideline
---
Read ./docs/design-guideline.md and ./docs/design-story.md, then: $ARGUMENTS
```

---

## Key Takeaway

The bottleneck in vibe-coded UI quality is always the **specificity of human input**, not AI capability. More refs, more constraints, more structure → dramatically better output. Generic prompts produce generic results because AI optimizes for statistical average.

---

## Related
- [[Notes/Topics/ai-tools]] — ghost note
- [[Inbox/AI UIUX Design]] — source fleeting note
