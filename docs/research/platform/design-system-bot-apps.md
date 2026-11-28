# How open-source AI chat and agent apps build their design systems

> **Status: evidence for a proposal, not agreed.**

Research date: 2026-11-18 (`date +%F`). Every value was read from the default branch of the project's own repository that day, from `raw.githubusercontent.com`, the GitHub API (stars, licence, last push) or the npm registry (versions, weekly downloads, 2026-11-11 to 2026-11-17). Keys such as [OW] point to "Sources". "Insufficient data" means I looked and the primary source does not say. "[INFERENCE]" marks my reasoning. Not repeated here: the 16 workbench apps in [design-system-desktop-apps.md](design-system-desktop-apps.md) (Goose and Jan appear here only for the chat columns), the target values in [design-system.md](design-system.md), and the library survey in [design-system-building-blocks.md](design-system-building-blocks.md).

## 0. Findings in one page

1. **The conversation column is 750 to 928 px wide.** 9 of 17 apps state a width: AnythingLLM 750, agent-chat-ui 768, Cherry 800, Zed 850, Jan 880, LibreChat and HF chat-ui 768 rising to 896, Vercel `chatbot` 896, Open WebUI 928 (median of the largest value per app: 880). In a panel, Zed docks at 640 px and caps content at 850; LobeHub caps a side conversation at 560 px "so a conversation column must never grow into a work surface" (`layoutTokens.ts`). Tables 3 and 6.
2. **Chat text is 13 to 15 px, and the user can change it.** Vercel's template sets message text to 13 px, line height 1.65; HF chat-ui 0.94 rem (about 15 px); Cherry 14 px; lobe-ui 14 px. Seven apps ship a text-size control: Open WebUI (scale), LibreChat (`--ui-scale`), AnythingLLM (3 steps), big-AGI (3 steps), Chatbox (Mantine `scale`), Zed (agent sizes apart from UI), LobeHub (`fontSize`). Table 3.
3. **The default stack is shadcn plus Tailwind.** 9 of 17 apps use shadcn-style Radix with Tailwind, 14 of 17 use Tailwind (10 on version 4). 2 use a third-party kit (Chatbox: Mantine; big-AGI: MUI Joy), 1 ships its own kit (LobeHub: `@lobehub/ui`). 5 of 9 kits are shadcn registries. Section 5.
4. **The composer is a rounded box that grows.** Radius is `rounded-3xl` (Open WebUI, Jan), `rounded-2xl` (Goose, `chatbot`, agent-chat-ui, Khoj), 20 px (AnythingLLM, CopilotKit). It starts at 1 line (Chatbox, Zed, Roo 3, big-AGI 5) and stops at 4 lines (Zed), 192 px (AI Elements), 240 px (prompt-kit), 384 px (Open WebUI) or 800 px (LobeHub). Table 3 and 7.
5. **User text in a bubble, assistant text plain, is the common shape.** 7 of 17 apps and 6 of 9 kits show a filled user bubble; assistant text is plain in AI Elements, shadcn (`ghost` variant) and `chatbot`. Chatbox and Open WebUI make it a setting. Tables 3 and 7.
6. **Token inputs are few.** ChatKit's whole theme is `colorScheme`, `radius` (4 values), `density` (3), `baseSize` (14 to 18 px), accent and grey. lobe-ui takes 2 colours (neutral, primary). Cherry layers tokens in 4 files (primitives, runtime inputs, shadcn roles, product roles). The VS Code agents (Cline, Roo, Continue) own almost no tokens: they map `--vscode-*` variables, and Roo scales type off `--vscode-font-size`. Table 2.
7. **Agent parts recur, kits lack them.** Of 17 apps: reasoning block 13, tool-call card 13, approval or question prompt 12, mention or slash menu 12, context meter 12, plan or queue 11, terminal output 10, diff view 8. Of 8 kits: tool-call card 3, approval 3, diff 1, mention 1. Section 4.
8. **Licences limit copying code.** AGPL-3.0: Cherry, Khoj. GPL-3.0: Chatbox. Open WebUI adds a branding clause. LobeHub has its own community licence. NLUX is MPL-2.0 with an AI-training restriction. Copy ideas and numbers, not files, from these. Table 1.

## 1. Method

- 17 apps and 9 kits, chosen from the assignment list. Msty skipped (closed). Kits: ChatKit is included for its published theme options, but its renderer is hosted, so its components are not in the inventory.
- Files were read in full or searched by pattern. Where a value is a Tailwind class (for example `max-w-4xl`) the pixel value is [INFERENCE: Tailwind scale, 4xl is 56 rem].
- Inventory (section 4): a component counts when a file or export in the chat directories has its name. Counts are lower bounds: a control built inline, or a hook with no component file, is not counted.
- Hot spots were read by hand; wide scans used file names only.

## 2. The apps

**Table 1. Identity, shell, component layer, styling (a)**

| App | Stars, licence, last push | Shell | (a) Component layer | (b) Styling |
|---|---|---|---|---|
| Open WebUI | 159,020; custom BSD-3 style with branding clause; 2026-11-18 [OW] | none in repo (web) | Svelte 5, own components, `bits-ui` headless | Tailwind 4 |
| LibreChat | 47,317; MIT; 2026-11-18 [LC] | none in repo | React, 20 Radix packages, own `@librechat/client` and `@librechat/chat` | Tailwind 4 |
| LobeHub (was LobeChat) | 85,772; LobeHub Community License (Apache-2.0 based, extra terms); 2026-11-18 [LH] | Electron 44.5.1 | `@lobehub/ui` 6.16, own kit on `@base-ui/react` | Emotion, StyleX in the kit |
| Cherry Studio | 53,624; AGPL-3.0; 2026-11-18 [CH] | Electron 45.2.2 | `@cherrystudio/ui`, shadcn `new-york`, 20 Radix packages | Tailwind 4 |
| Chatbox | 42,414; GPL-3.0; 2026-11-18 [CB] | Electron ^35.7.5 | Mantine 7, MUI icons | Tailwind 3.4 plus Emotion |
| AnythingLLM | 68,398; MIT; 2026-11-18 [AL] | none in repo | React, own components, no kit | Tailwind 3.3 |
| HF chat-ui | 11,044; Apache-2.0; 2026-11-17 [HF] | none (web) | Svelte 5, `bits-ui` | Tailwind 4 |
| Cline | 71,751; Apache-2.0; 2026-11-17 [CL] | VS Code extension | 11 Radix packages, HeroUI, cva | Tailwind 4, styled-components |
| Roo Code (archived) | 24,237; Apache-2.0; 2026-05-15 [RO] | VS Code extension | 15 Radix packages, `@vscode/webview-ui-toolkit` | Tailwind 4, styled-components |
| Continue | 36,509; Apache-2.0; 2026-11-16 [CO] | VS Code extension | Headless UI, own components | Tailwind 3.2, styled-components |
| Zed agent panel | 95,275; Apache-2.0 and GPL files; 2026-11-18 [ZE] | native (GPUI) | own, `crates/agent_ui` | Rust, theme JSON |
| Goose | 56,750; Apache-2.0; 2026-11-18 [GO] | Electron 45.3.2 | shadcn pattern, 15 Radix packages | Tailwind 4 |
| Jan | 45,798; Apache-2.0 (LICENSE header); 2026-11-18 [JA] | Tauri 2 | shadcn pattern, 15 Radix packages | Tailwind 4 |
| Vercel `chatbot` (was ai-chatbot) | 21,065; Apache-2.0 (LICENSE header); 2026-11-03 [VC] | none (web) | shadcn `radix-maia`, AI Elements copies | Tailwind 4 |
| LangChain agent-chat-ui (archived) | 3,253; MIT; 2026-11-03 [AC] | none (web) | shadcn `new-york`, 7 Radix packages | Tailwind 4 |
| Khoj | 38,170; AGPL-3.0; 2026-08-02 [KH] | Electron 39.8.5 (`src/interface/desktop`) | shadcn style, 22 Radix packages | Tailwind 3.4 |
| big-AGI | 7,168; MIT; 2026-11-18 [BA] | none (web) | MUI Joy 5.0.0-beta.52 | Emotion |

**Table 2. Token store, naming, themes (c) and settings (g)**

| App | (c) Token store and naming | (g) Size or density setting; OS theme; user themes |
|---|---|---|
| Open WebUI | `@theme` grey ramp `--color-gray-50..950` in OKLCH, 12 steps, no role names (`tailwind.css`). Themes: system, dark, oled-dark, light, plus `her` behind a flag (`Settings/General.svelte`) | `--app-text-scale` scales `html` font size; custom font family (`text-scale.ts`). OS: yes. User themes: `static/custom.css` exists, contents not read |
| LibreChat | Role names `--text-primary`, `--surface-primary`, `--header-primary` as RGB triplets (`defaults.css`). Versioned data-only `ThemeDefinition`: appearance registry for radius, control height, spacing, fonts, shadows (`theme/README.md`). 5 modes: light, dark, system, 2 high-contrast | `--ui-scale` multiplies root font size (`style.css`). OS: yes. User themes: yes, `ThemeDefinition` |
| LobeHub | lobe-ui: 4 token groups neutral, palette, primary, static (`createLobeToken.ts`); antd-style names such as `fontSize`, `controlHeightSM` | `fontSize`, `neutralColor`, `primaryColor` in settings (`general.ts`). OS: Insufficient data. User themes: any hex as neutral or primary (`customNeutral.ts`) |
| Cherry | 4 one-way layers: `tokens.css` primitives `--cs-*`, `theme-input.css`, `shadcn.css`, `product.css` with `--chat-user`, `--chat-message-well`, `--composer-surface` (`contract.css`) | User primary colour, UI font and code font (`useUserTheme.ts`). OS: `ThemeMode.system` (`useTheme.ts`). Themes: light, dark |
| Chatbox | `--chatbox-tint-*`, `--chatbox-background-*` plus shadcn names in `tailwind.config.js`; Mantine theme maps all colours to those variables | Mantine `scale` (`mantine-theme.ts`). OS: yes, change listener (`useAppTheme.ts`). 3 colour presets: default, claude-classic, mist-blue; 4 inputs each (`theme-colors.ts`) |
| AnythingLLM | `--theme-bg-primary`, `--theme-text-primary`, `--theme-bg-chat-input` and so on; `[data-theme="light"]` overrides (`index.css`, `tailwind.config.js`) | 3 text sizes. OS: system, light, dark (`useTheme.js`). User themes: Insufficient data |
| HF chat-ui | Tailwind defaults, grey ramp redefined, plus `--text-xxs`, `--text-smd` (`main.css`) | No size setting found. OS: yes (`app.html`). User themes: none found |
| Cline | `@theme` maps `--color-background: var(--vscode-sideBar-background)` and others (`theme.css`) | Follows VS Code theme and font size |
| Roo Code | `@theme` with `--color-vscode-*`; type scale on `--vscode-font-size` (`index.css`) | Follows VS Code |
| Continue | `--vscode-*` lists in `theme.ts`; Tailwind colours via `varWithFallback` | Follows VS Code |
| Zed agent | Theme JSON ([desktop apps](design-system-desktop-apps.md)) | `agent_ui_font_size`, `agent_buffer_font_size`; OS: yes (`default.json`) |
| Goose | MCP-style role tokens, 3 themes ([desktop apps](design-system-desktop-apps.md)) | OS: yes |
| Jan | shadcn names, 2 themes ([desktop apps](design-system-desktop-apps.md)) | OS: yes; `coloredUserBubble` option (`MessageItem.tsx`) |
| Vercel `chatbot` | shadcn names in OKLCH, plus `--shadow-card`, `--shadow-composer`, `--shadow-float` (`globals.css`); radius 0.625 rem | Insufficient data |
| agent-chat-ui | shadcn `new-york` (`components.json`); token file not read | Insufficient data |
| Khoj | shadcn HSL variables, `--radius: 0.5rem`; "GitHub" and "GitHub Dark" themes (`globals.css`) | OS: yes (`layout.tsx`). Size: Insufficient data |
| big-AGI | Joy `extendTheme`; neutral palette plus custom `accent` lime; light and dark schemes (`app.theme.ts`) | `contentScaling` xs, sm, md and a complexity mode (`store-ui.ts`). OS: Insufficient data |

**Table 3. Type (d) and chat layout numbers (d). Message text against interface text where a file states both**

| App | Typeface and sizes | Column, composer, sidebar, spacing, bubbles |
|---|---|---|
| Open WebUI | System stack first, then Inter; root 1 rem times scale; sidebar items 0.8125 rem (`app.css`). Message text size: Insufficient data | Column `max-w-[58rem]` (928 px), full width in "widescreen"; composer `rounded-3xl`, textarea `max-h-96` (384 px); sidebar 245 default, 220 to 480; messages `mb-3 px-3.5`; user bubble on by default (`chatBubble ?? true`), `rounded-3xl`, `max-w-[90%]` |
| LibreChat | Inter, Roboto Mono, Inconsolata, bundled; sizes 0.75 to 1.25 rem; markdown text 1 rem (`style.css`) | Column `md:max-w-3xl xl:max-w-4xl` (768, 896), 58 and 70 rem for parallel content (`width.ts`); composer 48 rem, 56 rem at `xl`; user-side bubble exists (`MessageRow.tsx`) |
| LobeHub | lobe-ui `fontSize` 14, `lineHeight` 1.5714, `fontSizeSM` 12, `fontSizeLG` 16 (`static.ts`) | Sidebar 280, header 64, textarea 160 default and 800 max, portal 400 (max 1280), conversation min 960, `MAX_WIDTH` 1024 (`layoutTokens.ts`); `ChatItem` variants `bubble`, `docs`; padding 24 above, 12 below |
| Cherry | System stack with Ubuntu first; code Cascadia Code, Fira Code; body 14 px, line 1.6 (`font.css`, `index.css`) | Narrow mode 800 px (`NarrowLayout.tsx`); sidebar 200, assistants 275, topic list 275, top bar 44 (`responsive.css`); user message is a tinted block `--chat-user` |
| Chatbox | System stack; code `source-code-pro`; Mantine headings 40, 32, 24, 18, 16 px (`index.css`, `mantine-theme.ts`) | Composer 1 row up to `min(12, max(4, floor(viewport/60)))` rows (`MessageInputField.tsx`); layout setting `bubble` or `classic` (`Message.tsx`); column width: Insufficient data |
| AnythingLLM | Message size `text-xs`, `text-sm` or `text-base` by setting (`TextSizeMenu`) | Column and composer 750 px; composer `rounded-[20px]`; sidebar 250 px (`ChatHistory`, `PromptInput`, `Sidebar`) |
| HF chat-ui | Message text `--text-smd` 0.94 rem (`ChatMessage.svelte`, `main.css`) | Column `max-w-3xl`, `xl:max-w-4xl` (768, 896); gap `gap-6 sm:gap-8`; composer up to 4 lines; sidebar 260; assistant message is a bordered `rounded-2xl` card; user: Insufficient data (`ChatWindow.svelte`, `+layout.svelte`) |
| Cline | VS Code font; thinking row 13 px (`ThinkingRow.tsx`) | Panel; no column width |
| Roo Code | `xs` 0.85, `sm` 0.9, `base` 1, `lg` 1.1 times `--vscode-font-size` (`index.css`) | Composer `minRows={3}`, `rounded-lg` (`ChatTextArea.tsx`) |
| Continue | Extra size `2xs` 11 px; radius 0.5 rem (`tailwind.config.cjs`) | Panel; Insufficient data |
| Zed agent | UI 16 px; agent UI falls back to it; user messages `agent_buffer_font_size` 12 (`default.json`) | Panel `default_width` 640, `flexible` true, `limit_content_width` true, `max_content_width` 850, threads sidebar 300, dock left; composer `min_lines` 1, `max_lines` 4 (`thread_view.rs`) |
| Goose | Base 16 px ([desktop apps](design-system-desktop-apps.md)) | Composer `rounded-2xl`; user bubble inverted colours, `rounded-xl`, `max-w-[85%]`; assistant `w-full`; column width: Insufficient data (`ChatInputCard.tsx`, `UserMessage.tsx`, `GooseMessage.tsx`) |
| Jan | Inter; body about 14 px ([desktop apps](design-system-desktop-apps.md)) | Column `max-w-[880px] px-4 md:px-6`; composer `rounded-3xl`; user bubble `rounded-md`, `max-w-[80%]` (`conversation-column.tsx`, `ChatInput.tsx`, `MessageItem.tsx`) |
| Vercel `chatbot` | Geist, Geist Mono; message text 13 px, line 1.65 (`message.tsx`) | Column `max-w-4xl` (896); message gap 20, 28 at `md`; composer `rounded-2xl`, buttons `h-7` (28 px); sidebar 16 rem; user bubble `rounded-2xl`, `max-w-[min(80%,56ch)]`, assistant plain (`messages.tsx`, `multimodal-input.tsx`, `sidebar.tsx`) |
| agent-chat-ui | Insufficient data | Column and composer `max-w-3xl` (768); user bubble `rounded-3xl bg-muted`; composer `rounded-2xl` (`thread/index.tsx`, `human.tsx`) |
| Khoj | Noto Sans (`globals.css`) | Message block margin 12, radius 16, padding 8 and 16 px (`chatMessage.module.css`); composer `rounded-2xl`; title `max-w-screen-md` (768) |
| big-AGI | Inter, JetBrains Mono; chat line height 1.75; code 0.75 rem (xs, sm) and 0.875 rem (md) (`app.theme.ts`) | Drawer rows 36, 36, 40 px; composer `minRows` 5, `maxRows` 10 (3.5 and 8 on mobile); minimum chat pane 18 rem; full-width message setting (`Composer.tsx`, `ChatMessage.tsx`) |

**Table 4. Markdown, code, maths, diagrams (e)** (from package files; Zed renders markdown natively, library Insufficient data)

| App | Markdown | Code highlight | Maths | Diagrams |
|---|---|---|---|---|
| Open WebUI | `marked` plus own katex extension | `highlight.js`, CodeMirror, `github-dark` CSS | KaTeX | Mermaid |
| LibreChat | `react-markdown`, micromark math | `rehype-highlight`, Monaco | `remark-math`, `rehype-katex` | Mermaid |
| LobeHub | `react-markdown`, `marked`; kit uses `@lobehub/streamdown` | Shiki | via kit | via kit (`Mermaid`) |
| Cherry | `streamdown`, `markdown-it` | CodeMirror | `remark-math`, KaTeX | Viz.js (DOT) |
| Chatbox | `react-markdown` | `highlight.js`, `react-syntax-highlighter`, Shiki | `rehype-katex` | Mermaid |
| AnythingLLM | `markdown-it` | `highlight.js` | KaTeX | Insufficient data |
| HF chat-ui | `marked` | `highlight.js` | KaTeX | Insufficient data |
| Cline | `react-markdown`, `marked` | `rehype-highlight` | none found | Mermaid |
| Roo Code | `react-markdown` | `rehype-highlight`, Shiki | KaTeX | Mermaid |
| Continue | `react-markdown` | `react-syntax-highlighter`, `rehype-highlight` | `rehype-katex` | Mermaid |
| Goose | `react-markdown` | `react-syntax-highlighter` | KaTeX | none found |
| Jan | `react-markdown`, `streamdown` | Shiki, `@streamdown/code` | `@streamdown/math` | `@streamdown/mermaid` |
| Vercel `chatbot` | `streamdown` | Shiki, CodeMirror | `@streamdown/math` | `@streamdown/mermaid` |
| agent-chat-ui | `react-markdown` | `react-syntax-highlighter` | KaTeX | none found |
| Khoj | `markdown-it` | `markdown-it-highlightjs` | KaTeX | Mermaid, Excalidraw |
| big-AGI | `react-markdown` | `prismjs` | `rehype-katex` | none found |

**Table 5. Named components for streaming, thinking, tools, approvals, citations, errors (f)**

| App | Streaming | Thinking | Tool calls | Approvals and questions | Citations | Errors |
|---|---|---|---|---|---|---|
| Open WebUI | pulsing cursor, `Skeleton` | `Collapsible` type `reasoning` | `ToolCallDisplay`, `MCPApp` | `AskUserCard`, `ElicitationDialog` | `Citations`, `CitationModal` | `Error` |
| LibreChat | `LoadingDots`, `PendingTurn` | `Reasoning`, `Thinking` | `ToolCall`, `ToolCallGroup`, `BashCall` | `PendingToolApprovalPanel`, `AskUserQuestion` | `Sources` | `AgentError`, `LimitError` |
| LobeHub | Insufficient data | `Thinking` | `Tool/Inspector` | `InterventionBar`, `ApprovalActions` | Insufficient data | `ErrorContent` |
| Cherry | `MessageProcessGroup` | `ThinkingBlock` | `MessageTool` | `AskUserQuestionCard` | `CitationsList`, `CitationSup` | `ErrorBlock` |
| Chatbox | `MessageLoading` | `ReasoningInlineSummary` | `ToolCallPartUI` | Insufficient data | Insufficient data | `GenericMessageError`, `QuotaExhaustedError` |
| AnythingLLM | Insufficient data | `ThoughtContainer`, `ChainOfThought` | Insufficient data | `EmailApprovalRequest`, `ClarifyingQuestion` | `Citation`, `SourcesSidebar` | Insufficient data |
| HF chat-ui | `TurnWaitBanner` | `OpenReasoningResults` | `ToolUpdate`, `ToolCallsSummary` | `AskQuestion`, `ElicitationForm` | Insufficient data | Insufficient data |
| Cline | `useThinkingLoaderRow` | `ThinkingRow` | `CommandOutputRow` | `AutoApproveBar` | none found | `ErrorRow` |
| Roo Code | Insufficient data | `ReasoningBlock` | `CommandExecution`, `McpExecution` | `BatchFilePermission`, `BatchDiffApproval` | none found | `ErrorRow` |
| Continue | `StreamingToolbar`, `ThinkingIndicator` | `ThinkingBlockPeek` | `SimpleToolCallUI` | `PendingToolCallToolbar` | none found | `StreamError` |
| Zed agent | Insufficient data | Insufficient data | `terminal_tool_header` | `PermissionSelection`, `elicitation.rs` | none found | Insufficient data |
| Goose | `LoadingGoose` | `ThinkingContent` | `ToolCallWithResponse` | `ToolCallConfirmation`, `ToolApprovalButtons` | none found | `ErrorBoundary` |
| Jan | `shimmer` | `reasoning`, `chain-of-thought` | `tool`, `ToolCallCard` | `ToolApprovalDialog` | `Citations`, `WebCitationChip` | `ErrorDialog` |
| Vercel `chatbot` | `shimmer` | `reasoning` | `tool` states: input-streaming, input-available, approval-requested, approval-responded, output-available | none found | none found | none found |
| agent-chat-ui | Insufficient data | none found | `tool-calls` | `agent-inbox` | none found | none found |
| Khoj | `loading` | none found | none found | none found | `referencePanel` | none found |
| big-AGI | Insufficient data | Insufficient data | none found | none found | `InReferenceToBubble` | `BlockPartError` |

## 3. The kits

**Table 6. Component kits for AI interfaces**

| Kit | Version, licence, weekly npm downloads | Built on | Components | Numbers and tokens |
|---|---|---|---|---|
| Vercel AI Elements [KE] | CLI `ai-elements` 1.9.1; Apache-2.0; 159,692 | shadcn registry, Radix, Streamdown, Shiki, `use-stick-to-bottom`, motion | 49: agent, artifact, attachments, chain-of-thought, checkpoint, code-block, confirmation, context, conversation, inline-citation, message, model-selector, plan, prompt-input, question, queue, reasoning, sources, suggestion, task, terminal, tool, web-preview and more | Message text `text-sm`; user bubble `rounded-lg bg-secondary px-4 py-3`, `max-w-[95%]`; textarea `min-h-16 max-h-48` (64 to 192 px) |
| assistant-ui [KA] | `@assistant-ui/react` 0.15.37; MIT; 3,359,715 | Radix, zustand, own store | 18 headless groups (thread, message, composer, attachment, branchPicker, reasoning, chainOfThought, suggestion, threadList, queueItem, selectionToolbar and more) and 134 styled elements | Styled layer is shadcn-style source; sizes Insufficient data |
| prompt-kit [KP] | no npm package; repo `package.json` 0.1.0; MIT; install by shadcn registry | shadcn, Radix, Shiki, `use-stick-to-bottom` | 21: chat-container, message, prompt-input, prompt-suggestion, reasoning, thinking-bar, chain-of-thought, tool, steps, source, scroll-button, response-stream, text-shimmer, code-block, jsx-preview and more | Composer `maxHeight` 240; user bubble `rounded-lg bg-secondary p-2` |
| CopilotKit UI [KC] | `@copilotkit/react-ui` 1.89.0; MIT; 326,482 (`react-core` 783,549) | Plain CSS files, Headless UI, `react-markdown` | 21 chat files: `Chat`, `Sidebar`, `Popup`, `Messages`, `Input`, `Suggestions`, `CodeBlock`, `AttachmentQueue`, `Window` and more | 30 `--copilot-kit-*` variables in `colors.css`; input radius 20 px; user message `max-width: 80%`, radius 15 px |
| Ant Design X [KX] | `@ant-design/x` 2.10.0; MIT; 119,653 | Ant Design 6, `@ant-design/cssinjs` | 17: Bubble, Sender, Conversations, Prompts, Suggestion, Welcome, Attachments, ThoughtChain, Think, Actions, FileCard, Sources, Folder, CodeHighlighter, Mermaid, XProvider, Notification; plus `x-markdown`, `x-card`, `x-sdk` | Antd tokens; Sender radius is 2 times `borderRadius`; typing cursor `0.8s` |
| NLUX [KN] | `@nlux/react` 2.17.1; MPL-2.0 with AI-training restriction (`LICENSE`); 8,772 | Own, plain CSS themes | 13 React parts: Avatar, ChatItem, ChatSegment, Composer, Conversation, ConversationStarters, Greeting, LaunchPad, Loader, MessageRenderer, ExceptionsBox, StreamContainer | 4 themes (claude, luna, nova, openai) plus `unstyled`; bubble and list item layouts |
| lobe-ui [LU] | `@lobehub/ui` 6.16.2; MIT; 627,917 | `@base-ui/react`, StyleX, `@emotion/css` | 12 chat parts: BackBottom, Bubble, ChatHeader, ChatInputArea, ChatItem, ChatList, EditableMessage, EditableMessageList, LoadingDots, MessageInput, MessageModal, TokenTag; 120 folders in `src` | Control heights 18, 27, 45; `fontSize` 14; radius outer 6 |
| shadcn/ui [SH] | CLI `shadcn` 4.23.0; MIT; 18,886,105 | Radix, Base UI or React Aria, chosen per base | Bubble, Message, Message Scroller, Input Group, Trace; 21 "AI Elements" patterns (chat, reasoning, tool, plan, queue, confirmation, sources, terminal, test-results and more); a chatbot template repo (1,208 stars, MIT) | Bubble `rounded-xl px-3 py-2 text-sm`, `max-w-[80%]`, 7 variants (default, secondary, muted, tinted, outline, ghost, destructive); scroller gap 32 px; input group `h-9` |
| OpenAI ChatKit [KO] | `@openai/chatkit` 1.9.0 and `chatkit-react` 1.6.1; repo Apache-2.0, npm MIT; 130,030 and 116,003 | Hosted renderer, only types in the repo | Not open: types name threads, tool and reasoning display, widgets, entity tags, source annotations, attachments, start prompts, command menu | `ThemeOption`: `colorScheme`, `radius` pill, round, soft, sharp, `density` compact, normal, spacious, `baseSize` 14 to 18 px, accent, grey, surface |

## 4. Inventory of chat components

Counts are file or export names found, 17 apps and 8 kits (ChatKit excluded). Lower bounds. Send and stop are a state of one send button in most code, so they are not counted.

| Component | Apps (of 17) | Kits (of 8) | Note |
|---|---|---|---|
| Message turn, user and assistant | 17 | 8 | |
| Composer or prompt input | 16 | 7 | agent-chat-ui builds it inline |
| Code block with copy | 11 | 8 | |
| Attachment chip or file preview | 13 | 5 | |
| Reasoning or thinking block | 13 | 5 | |
| Tool-call card | 13 | 3 | |
| Approval or question prompt | 12 | 3 | |
| Mention or slash menu | 12 | 1 | assistant-ui `composer-trigger-popover` |
| Context or token meter | 12 | 3 | |
| Conversation or thread list | 11 | 3 | |
| Plan, task or queue | 11 | 4 | |
| Streaming or loading indicator | 10 | 6 | |
| Terminal or command output | 10 | 3 | |
| Artefact, canvas or side panel | 9 | 3 | |
| Message actions (copy, retry, edit) | 9 | 2 | |
| Empty or welcome state | 9 | 3 | |
| Citation or sources | 6 | 5 | |
| Suggestion chips or starters | 8 | 7 | |
| Error block | 8 | 3 | |
| Diff view | 8 | 1 | |
| Branch, regenerate or fork | 7 | 1 | |
| Voice or audio input | 6 | 2 | |
| Scroll-to-bottom control | 5 | 5 | |
| Model picker | 8 | 3 | LobeHub, Cherry, big-AGI, Goose have one, not as a named component |

## 5. Counts

| Question | Count | Names |
|---|---|---|
| shadcn-style Radix plus Tailwind | 9 of 17 | LibreChat, Cherry, Cline, Roo Code, Goose, Jan, Vercel `chatbot`, agent-chat-ui, Khoj |
| Third-party styled kit | 2 | Chatbox (Mantine), big-AGI (MUI Joy) |
| Own kit, published | 1 | LobeHub (`@lobehub/ui`) |
| Own components with Tailwind | 4 | Open WebUI and HF chat-ui (both `bits-ui`), AnythingLLM, Continue (Headless UI) |
| Native | 1 | Zed |
| Tailwind 4 / 3 | 10 / 4 | 3 apps do not use Tailwind: LobeHub, big-AGI, Zed |
| Kits that are shadcn registries | 5 of 9 | AI Elements, assistant-ui styled layer, prompt-kit, shadcn/ui, plus agent-chat-ui style copies in `chatbot` |
| Markdown renderer (dependency present) | `react-markdown` 10, `marked` 4, `streamdown` 3, `markdown-it` 3 | an app can use more than one |
| Code highlighting | Shiki 6, `highlight.js` 5, `rehype-highlight` or lowlight 5, `react-syntax-highlighter` 4, Prism 1 | |
| Maths | KaTeX family 15 of 16 | all but Cline |
| Mermaid | 9 of 16 | Open WebUI, LibreChat, Chatbox, Cline, Roo, Continue, Jan, `chatbot`, Khoj |
| States a column width | 9 of 17, and LobeHub in part | 750, 768, 800, 850, 880, 896, 896, 896, 928 px (largest value per app) |
| States a composer maximum | 8 of 17 | Zed 4 lines, AI Elements 192 px, prompt-kit 240 px, Open WebUI 384 px, LobeHub 800 px, Chatbox 4 to 12 rows, big-AGI 10 rows, HF 4 lines |
| Shell | Electron 5, Tauri 1, native 1, VS Code 3, none in repo 7 | |

## What to copy

| Lesson | Evidence | How it applies to a dense workbench with an agent panel |
|---|---|---|
| Cap reading width at about 850 px, centre it | 9 apps state 750 to 928 px; Zed `max_content_width` 850 | Put the cap on message text only; tool and result cards may be wider. Never let it fill a 1,600 px panel |
| Treat the agent panel as a docked side panel with its own width | Zed 640 default, flexible; LobeHub portal 400, conversation cap 560 | Default 420 to 560 px, resizable, `min` where the composer still fits |
| Message text 13 to 14 px, line height 1.5 to 1.65 | `chatbot` 13/1.65; Cherry 14/1.6; lobe-ui 14/1.57 | Matches the 13 to 14 px workbench base in [design-system-desktop-apps.md](design-system-desktop-apps.md); use one step above control text, not 16 |
| One user-set size, applied to the root | Open WebUI, LibreChat, AnythingLLM, big-AGI, Chatbox | A 3-step control (small, normal, large) scaling the panel only |
| Composer: rounded box, 1 line growing to 4 to 8 lines, scroll after | Zed 1 to 4, AI Elements 64 to 192 px, Chatbox 4 to 12 rows | Start 1 to 2 lines, cap near 8 lines, radius 8 to 12 px rather than pill |
| User message as a quiet filled block, assistant as plain text | AI Elements, shadcn `ghost`, `chatbot`, Cherry `--chat-user` | Tint one surface step, no avatar, so tool cards stand out |
| Give tool calls one card shape with named states | AI Elements `tool` states; shadcn `Trace` ("every step has the same shape") | States: input-streaming, input-available, approval-requested, approval-responded, output-available, output-error. Same card for run, plan and simulation steps |
| Make approval a first-class prompt, not a dialog | 12 of 17 apps; Goose `ToolApprovalButtons`; Roo `BatchDiffApproval`; AI Elements `confirmation` | Inline Approve, Deny, Edit on the pending step; auto-approve mode in the composer bar |
| Collapse reasoning to one line, expand on demand | Cline `ThinkingRow` max 200 px with 250 ms; AI Elements `reasoning`; Open WebUI `Collapsible` | Default collapsed once the answer starts; keep the timer text small |
| Show context use as a small meter in the composer | 12 of 17 apps; AI Elements `context`; Zed, Cherry, Roo | One ring or bar; tooltip with tokens and cost |
| Keep tokens in 3 or 4 layers, expose 2 to 5 inputs | Cherry 4 layers; ChatKit 5 inputs; lobe-ui 2 inputs | Primitives, roles, chat roles (`--chat-user`, `--composer-surface`), runtime inputs (accent, density) |
| Consume host tokens in an embedded panel | Cline, Roo, Continue map `--vscode-*`; Roo scales type 0.85, 0.9, 1, 1.1 | If the panel lives inside the workbench shell, read the workbench variables; do not fork a second palette |
| Use a ready kit for plumbing, own the look | AI Elements 49 parts, assistant-ui 134, prompt-kit 21, all copy-in source | Take `conversation`, `message`, `prompt-input`, `reasoning`, `tool`, `confirmation` shapes; restyle to workbench sizes |

## Limits of this study

- Only the default branch on 2026-11-18. Stars and pushes change daily.
- The inventory uses file names. It misses inline controls, hooks without components and parts whose file name differs from the part (for example the model picker in LobeHub, Cherry, big-AGI, Goose). Treat counts as lower bounds.
- Many sizes are Tailwind classes. I did not render any app, so no measured pixel value, and I did not check that a default value is the one a user sees.
- Open WebUI message text size, Continue and Cline layout, agent-chat-ui type, Chatbox column width and Khoj text size: Insufficient data.
- ChatGPT, Claude and other closed chat apps are not here; they are covered elsewhere. ChatKit's renderer is hosted and not read.
- Licences: LobeHub's `package.json` says MIT while its `LICENSE` is the Community License; Open WebUI and Zed licence files are custom or mixed. Check before any reuse.
- The 17 apps skew to web and Electron stacks. The three VS Code extensions and Zed are the only panel-style agents.

## Sources

All paths are on the default branch (`main`, except LobeHub `canary`, lobe-ui `master`, AnythingLLM `master`, Khoj `master`, NLUX `latest`), read 2026-11-18. Base `https://github.com/<repo>/blob/<branch>/`.

| Key | Repo and files |
|---|---|
| [OW] | [open-webui/open-webui](https://github.com/open-webui/open-webui): `package.json`, `LICENSE`, `src/tailwind.css`, `src/app.css`, `src/lib/utils/text-scale.ts`, `src/lib/components/chat/{Chat,MessageInput,Messages,Placeholder}.svelte`, `.../chat/Messages/{Message,UserMessage,ResponseMessage,CodeBlock}.svelte`, `.../layout/Sidebar.svelte`, `.../chat/Settings/General.svelte`, `.../common/Collapsible.svelte` |
| [LC] | [LibreChat-AI/LibreChat](https://github.com/LibreChat-AI/LibreChat): `client/package.json`, `client/src/style.css`, `packages/client/src/theme/{README.md,defaults.css,fonts.css,context/ThemeProvider.tsx}`, `packages/chat/src/components.ts`, `packages/chat/src/components/messages/{width.ts,MessageRow.tsx}`, `packages/chat/src/components/composer/Frame.tsx` |
| [LH] | [lobehub/lobehub](https://github.com/lobehub/lobehub): `package.json`, `LICENSE`, `apps/desktop/package.json`, `packages/const/src/layoutTokens.ts`, `packages/types/src/user/settings/general.ts`, `src/features/Conversation/` |
| [LU] | [lobehub/lobe-ui](https://github.com/lobehub/lobe-ui): `package.json`, `src/styles/theme/{createLobeToken.ts,customNeutral.ts,token/static.ts}`, `src/chat/ChatItem/{ChatItem.tsx,style.ts}` |
| [CH] | [CherryHQ/cherry-studio](https://github.com/CherryHQ/cherry-studio): `package.json`, `packages/ui/{README.md,components.json}`, `packages/ui/src/styles/{contract,tokens,theme-input,product}.css`, `src/renderer/assets/styles/{font,index,responsive}.css`, `src/renderer/components/chat/layout/NarrowLayout.tsx`, `src/renderer/hooks/{useTheme,useUserTheme}.ts` |
| [CB] | [chatboxai/chatbox](https://github.com/chatboxai/chatbox): `package.json`, `tailwind.config.js`, `src/renderer/theme/mantine-theme.ts`, `src/shared/theme-colors.ts`, `src/renderer/hooks/useAppTheme.ts`, `src/renderer/components/chat/Message.tsx`, `src/renderer/components/InputBox/MessageInputField.tsx` |
| [AL] | [Mintplex-Labs/anything-llm](https://github.com/Mintplex-Labs/anything-llm): `frontend/{package.json,tailwind.config.js}`, `frontend/src/{index.css,ThemeContext.jsx,hooks/useTheme.js}`, `frontend/src/components/WorkspaceChat/ChatContainer/{ChatHistory,PromptInput,TextSizeMenu}/index.jsx`, `frontend/src/components/Sidebar/index.jsx` |
| [HF] | [huggingface/chat-ui](https://github.com/huggingface/chat-ui): `package.json`, `src/app.html`, `src/styles/main.css`, `src/lib/components/chat/{ChatWindow,ChatMessage,ChatInput}.svelte`, `src/routes/+layout.svelte` |
| [CL] | [cline/cline](https://github.com/cline/cline): `apps/vscode/webview-ui/package.json`, `.../src/{index.css,theme.css}`, `.../src/components/chat/ThinkingRow.tsx` |
| [RO] | [RooCodeInc/Roo-Code](https://github.com/RooCodeInc/Roo-Code): `webview-ui/package.json`, `webview-ui/src/index.css`, `webview-ui/src/components/chat/ChatTextArea.tsx` |
| [CO] | [continuedev/continue](https://github.com/continuedev/continue): `gui/package.json`, `gui/tailwind.config.cjs`, `gui/src/styles/theme.ts` |
| [ZE] | [zed-industries/zed](https://github.com/zed-industries/zed): `assets/settings/default.json`, `crates/agent_ui/src/conversation_view/thread_view.rs`, `crates/agent_ui/src/agent_panel.rs`, `LICENSE-APACHE`, `LICENSE-GPL` |
| [GO] | [aaif-goose/goose](https://github.com/aaif-goose/goose): `ui/desktop/package.json`, `ui/desktop/src/components/{ChatInputCard,UserMessage,GooseMessage,MarkdownContent}.tsx` |
| [JA] | [janhq/jan](https://github.com/janhq/jan): `web-app/package.json`, `web-app/src/components/ai-elements/conversation-column.tsx`, `web-app/src/containers/{ChatInput,MessageItem}.tsx` |
| [VC] | [vercel/chatbot](https://github.com/vercel/chatbot): `package.json`, `components.json`, `app/globals.css`, `components/chat/{message,messages,multimodal-input}.tsx`, `components/ui/sidebar.tsx`, `components/ai-elements/tool.tsx` |
| [AC] | [langchain-ai/agent-chat-ui](https://github.com/langchain-ai/agent-chat-ui): `package.json`, `components.json`, `src/components/thread/{index.tsx,messages/human.tsx}` |
| [KH] | [khoj-ai/khoj](https://github.com/khoj-ai/khoj): `src/interface/web/{package.json,tailwind.config.ts}`, `src/interface/web/app/{globals.css,layout.tsx}`, `src/interface/web/app/components/chatMessage/chatMessage.module.css` |
| [BA] | [enricoros/big-AGI](https://github.com/enricoros/big-AGI): `package.json`, `src/common/app.theme.ts`, `src/apps/chat/components/composer/Composer.tsx` |
| [KE] | [vercel/ai-elements](https://github.com/vercel/ai-elements): `LICENSE`, `packages/cli/package.json`, `packages/elements/package.json`, `packages/elements/src/{message,prompt-input,conversation,tool}.tsx`; [npm `ai-elements`](https://registry.npmjs.org/ai-elements/latest) |
| [KA] | [assistant-ui/assistant-ui](https://github.com/assistant-ui/assistant-ui): `packages/react/package.json`, `packages/react/src/primitives/`, `packages/ui/src/components/react/assistant-ui/elements/` |
| [KP] | [ibelick/prompt-kit](https://github.com/ibelick/prompt-kit): `package.json`, `components/prompt-kit/{prompt-input,message}.tsx` |
| [KC] | [CopilotKit/CopilotKit](https://github.com/CopilotKit/CopilotKit): `packages/react-ui/package.json`, `packages/react-ui/src/css/{colors,input,messages}.css`, `packages/react-ui/src/components/chat/` |
| [KX] | [ant-design/x](https://github.com/ant-design/x): `packages/x/package.json`, `packages/x/LICENSE`, `packages/x/components/`, `packages/x/components/sender/style/index.ts` |
| [KN] | [nlkitai/nlux](https://github.com/nlkitai/nlux): `LICENSE`, `packages/react/core/src/`, `packages/css/themes/src/` |
| [SH] | [shadcn-ui/ui](https://github.com/shadcn-ui/ui): `apps/v4/registry/new-york-v4/ui/{bubble,message,message-scroller,input-group}.tsx`, `apps/v4/content/docs/ai-elements/index.mdx`; [shadcn-ui/chatbot-template](https://github.com/shadcn-ui/chatbot-template) (GitHub API) |
| [KO] | [openai/chatkit-js](https://github.com/openai/chatkit-js): `README.md`, `packages/chatkit/types/index.d.ts` |
| npm | `https://api.npmjs.org/downloads/point/last-week/<package>` and `https://registry.npmjs.org/<package>/latest`, run 2026-11-18; window 2026-11-11 to 2026-11-17. `prompt-kit` returned "package not found". |
