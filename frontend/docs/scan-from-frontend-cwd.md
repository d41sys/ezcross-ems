[route /dashboard/visualization] - frontend/app/(dashboard)/dashboard/visualization/page.tsx
├── [layout] - frontend/app/layout.tsx
│   └── [Providers] - frontend/components/providers/index.tsx
│       └── [DesignSystemProvider] - frontend/components/providers/design-system-provider.tsx
├── [layout] - frontend/app/(dashboard)/dashboard/layout.tsx
│   ├── [AuthSessionProvider] - frontend/components/providers/session-provider.tsx
│   ├── [WorkspaceInitializer] - frontend/components/workspace/workspace-initializer.tsx
│   └── [DashboardShell] - frontend/components/layout/dashboard-shell.tsx (flex h-screen overflow-hidden focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-lg focus:px-4 focus:py-2 fixed inset-0 z-20 lg:hidden)
│       ├── [HeaderStateProvider] - frontend/components/layout/header-state.tsx
│       ├── [Sidebar] - frontend/components/layout/sidebar.tsx (shrink-0 ml-auto px-3 py-1.5 flex flex-col gap-0 px-1 pb-1 space-y-0.5 relative h-topbar items-center gap-1.5)
│       │   ├── [WorkspaceSwitcher] - frontend/components/workspace/workspace-switcher.tsx (w-full justify-between px-2 h-9 h-4 w-4 shrink-0 w-56 py-3 flex items-center h-3.5 w-3.5 gap-2)
│       │   │   ├── [DropdownMenuTrigger] - frontend/components/ui/dropdown-menu.tsx
│       │   │   ├── [Button] - frontend/components/ui/button.tsx
│       │   │   │   └── [Spinner] - frontend/components/ui/spinner.tsx
│       │   │   ├── [DropdownMenuContent] - frontend/components/ui/dropdown-menu.tsx
│       │   │   ├── [DropdownMenuLabel] - frontend/components/ui/dropdown-menu.tsx
│       │   │   ├── [DropdownMenuItem] - frontend/components/ui/dropdown-menu.tsx
│       │   │   └── [DropdownMenuSeparator] - frontend/components/ui/dropdown-menu.tsx
│       │   └── [Button] - frontend/components/ui/index.ts
│       ├── [TopBar] - frontend/components/layout/topbar.tsx (flex h-topbar shrink-0 items-center gap-4 px-5 min-w-0 flex-1 gap-2 rounded-[10px] lg:hidden gap-1 gap-1.5 hidden)
│       └── [PageTransition] - frontend/components/motion/page-transition.tsx (h-full)
└── [page] - frontend/app/(dashboard)/dashboard/visualization/page.tsx
