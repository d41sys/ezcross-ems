import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import path from 'path';
import { fileURLToPath } from 'node:url';
import { storybookTest } from '@storybook/addon-vitest/vitest-plugin';
import { playwright } from '@vitest/browser-playwright';
const dirname = typeof __dirname !== 'undefined' ? __dirname : path.dirname(fileURLToPath(import.meta.url));

const DOM_LIB_TESTS = [
  'test/lib/agent/rest-source.test.ts',
  'test/lib/agent/transcript.test.ts',
  'test/lib/experiments-api.test.ts',
];

// More info at: https://storybook.js.org/docs/next/writing-tests/integrations/vitest-addon
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, '.')
    }
  },
  test: {
    coverage: {
      provider: 'v8',
      reporter: ['text', 'json', 'html'],
      thresholds: {
        statements: 80,
        branches: 80,
        functions: 80,
        lines: 80,
      },
    },
    projects: [{
      extends: true,
      test: {
        name: 'unit',
        environment: 'jsdom',
        setupFiles: ['./test/setup.ts'],
        globals: true,
        include: [
          'test/*.{test,spec}.{ts,tsx}',
          'test/!(lib)/**/*.{test,spec}.{ts,tsx}',
          'test/lib/**/*.{test,spec}.tsx',
          ...DOM_LIB_TESTS,
        ],
        exclude: ['e2e/**', 'node_modules/**']
      }
    }, {
      extends: true,
      test: {
        name: 'unit-node',
        environment: 'node',
        setupFiles: ['./test/setup-node.ts'],
        globals: true,
        include: ['test/lib/**/*.{test,spec}.ts'],
        exclude: ['e2e/**', 'node_modules/**', ...DOM_LIB_TESTS]
      }
    }, {
      extends: true,
      plugins: [
      // The plugin will run tests for the stories defined in your Storybook config
      // See options at: https://storybook.js.org/docs/next/writing-tests/integrations/vitest-addon#storybooktest
      storybookTest({
        configDir: path.join(dirname, '.storybook')
      })],
      // Pre-bundle lazily imported heavy deps so Vite never re-optimises (and reloads) mid-run.
      optimizeDeps: {
        include: ['three', '@react-three/fiber', '@react-three/drei', 'zod', 'framer-motion', '@openuidev/react-lang'],
      },
      test: {
        name: 'storybook',
        setupFiles: ['./.storybook/vitest.setup.ts'],
        browser: {
          enabled: true,
          headless: true,
          provider: playwright({}),
          instances: [{
            browser: 'chromium'
          }]
        }
      }
    }]
  }
});