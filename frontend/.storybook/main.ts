import type { StorybookConfig } from '@storybook/nextjs-vite';

const config: StorybookConfig = {
  "stories": [
    "../components/**/*.stories.@(js|jsx|mjs|ts|tsx)",
    "../components/**/*.mdx"
  ],
  "addons": [
    "@chromatic-com/storybook",
    "@storybook/addon-vitest",
    "@storybook/addon-a11y",
    "@storybook/addon-docs",
    "@storybook/addon-onboarding"
  ],
  "framework": "@storybook/nextjs-vite",
  "staticDirs": [
    "../public"
  ],
  viteFinal: async (viteConfig) => ({
    ...viteConfig,
    // Stories mock the Python agent's REST API, and must not connect to a running agent server.
    define: { ...viteConfig.define, "process.env.NEXT_PUBLIC_EZC_WIRE_SOURCE": JSON.stringify("0") },
    // Pre-bundle lazily imported heavy deps so the dev server does not reload on first use.
    optimizeDeps: {
      ...viteConfig.optimizeDeps,
      include: [...(viteConfig.optimizeDeps?.include ?? []), "three", "@react-three/fiber", "@react-three/drei", "zod", "framer-motion", "@openuidev/react-lang"],
    },
  }),
};
export default config;