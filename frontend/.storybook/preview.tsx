import type { Decorator, Preview } from '@storybook/nextjs-vite'
import '../app/globals.css'
import '../app/workbench-look.css'
import { installFetchMock, withAppProviders, type MockApi } from './harness'

/* The theme class on <html> is set by next-themes (`forcedTheme` in the
 * harness), so :root tokens and portalled overlays follow the toolbar theme.
 * This frame only paints the canvas behind the story. */
const withTheme: Decorator = (Story, context) => {
  const theme = context.globals.theme ?? 'dark'
  return (
    <div data-look="workbench" className={theme} style={{ minHeight: '100vh', background: 'var(--surface-canvas)', color: 'var(--text-default)', padding: '2rem' }}>
      <Story />
    </div>
  )
}

const preview: Preview = {
  globalTypes: {
    theme: {
      name: 'Theme',
      description: 'Global theme for components',
      defaultValue: 'dark',
      toolbar: {
        icon: 'circlehollow',
        items: [
          { value: 'dark', title: 'Dark' },
          { value: 'light', title: 'Light' },
        ],
        showName: true,
      },
    },
  },
  // Order: decorators wrap outward, so providers sit inside the themed frame.
  decorators: [withAppProviders, withTheme],
  beforeEach: ({ parameters }) =>
    installFetchMock((parameters.mockApi as MockApi | undefined) ?? {}, { pending: parameters.apiPending === true }),
  parameters: {
    controls: {
      matchers: {
        color: /(background|color)$/i,
        date: /Date$/i,
      },
    },
    a11y: {
      test: 'todo',
    },
    layout: 'fullscreen',
    nextjs: { appDirectory: true },
    options: {
      // Big composed components sit above the primitives they are built from.
      storySort: {
        order: [
          'Foundations',
          'Components',
          'Primitives',
          ['Actions', 'Inputs', 'Display', 'Feedback', 'Overlays', 'Navigation'],
          'Charts',
          'Effects',
          'Features',
          '*',
        ],
      },
    },
  },
}

export default preview