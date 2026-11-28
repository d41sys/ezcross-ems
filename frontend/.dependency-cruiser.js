/** @type {import('dependency-cruiser').IConfiguration} */
module.exports = {
  forbidden: [
    {
      name: 'no-circular',
      severity: 'error',
      comment: 'Circular dependencies cause hard-to-debug issues',
      from: {},
      to: { circular: true },
    },
    {
      name: 'no-app-to-ui-primitives',
      severity: 'warn',
      comment: 'App pages should not import directly from components/ui — use feature components instead',
      from: { path: '^app/' },
      to: { path: '^components/ui/' },
    },
  ],
  options: {
    doNotFollow: {
      path: 'node_modules',
    },
    tsPreCompilationDeps: true,
    tsConfig: { fileName: 'tsconfig.json' },
    enhancedResolveOptions: {
      exportsFields: ['exports'],
      conditionNames: ['import', 'require', 'node', 'default'],
    },
    reporterOptions: {
      dot: { collapsePattern: 'node_modules/[^/]+' },
      archi: { collapsePattern: '^(?:packages|src|lib|app|test(s?)|spec(s?))/' },
    },
  },
};
