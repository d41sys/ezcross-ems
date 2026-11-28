import storybook from "eslint-plugin-storybook";

const config = [
  ...(await import('eslint-config-next/core-web-vitals')).default,
  ...(await import('eslint-config-next/typescript')).default,
  {
    rules: {
      // ── No console statements in production code ──────────────────────────
      'no-console': ['error', { allow: ['warn', 'error'] }],

      // ── Ban @phosphor-icons/react — use lucide-react instead ──────────────
      'no-restricted-imports': [
        'error',
        {
          paths: [
            {
              name: '@phosphor-icons/react',
              message: 'Use lucide-react instead.',
            },
          ],
        },
      ],

      // ── Warn on raw hex colors in className strings ───────────────────────
      'no-restricted-syntax': [
        'warn',
        {
          selector:
            "JSXAttribute[name.name='className'] Literal[value=/bg-\\[#|text-\\[#|border-\\[#/]",
          message:
            'Use design token classes (surface-*, brand-*) instead of raw hex colors.',
        },
      ],

      // ── TypeScript quality ────────────────────────────────────────────────
      '@typescript-eslint/no-explicit-any': 'warn',
      '@typescript-eslint/consistent-type-imports': [
        'error',
        { prefer: 'type-imports', fixStyle: 'inline-type-imports' },
      ],
      '@typescript-eslint/no-unused-vars': [
        'warn',
        { argsIgnorePattern: '^_', varsIgnorePattern: '^_' },
      ],

      // ── React ─────────────────────────────────────────────────────────────
      'react/self-closing-comp': 'warn',
      'react-hooks/exhaustive-deps': 'warn',
      'react-hooks/set-state-in-effect': 'warn',
      'react-hooks/immutability': 'warn',
    },
  },
  ...storybook.configs["flat/recommended"],
]

export default config
