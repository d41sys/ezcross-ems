import type { Metadata } from 'next'
import { ThemeProvider } from 'next-themes'
import { Toaster } from 'sonner'
import './globals.css'
import './workbench-look.css'
import '../styles/management-system.css'
import { Providers } from '../components/providers'
import { CommandPaletteProvider } from '../components/command-palette'

export const dynamic = 'force-dynamic'

export const metadata: Metadata = {
  // Social image paths are resolved against this; without it Next warns and assumes localhost:3000.
  metadataBase: new URL(process.env.AUTH_URL ?? 'http://localhost:3000'),
  title: 'DigiRES FaaS Platform',
  description: 'Flexibility-as-a-Service for district energy planning',
  openGraph: {
    title: 'DigiRES FaaS Platform',
    description: 'Flexibility-as-a-Service for district energy planning',
    images: ['/brand/digires-full.svg'],
  },
  twitter: {
    card: 'summary_large_image',
    title: 'DigiRES FaaS Platform',
    description: 'Flexibility-as-a-Service for district energy planning',
    images: ['/brand/digires-full.svg'],
  },
}

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode
}>) {
  return (
    <html lang="en" suppressHydrationWarning data-scroll-behavior="smooth">
      <body suppressHydrationWarning data-look="workbench" className="bg-(--surface-bg) text-(--text-default)">
        <ThemeProvider attribute="class" defaultTheme="light" enableSystem disableTransitionOnChange>
          <Providers>
            <CommandPaletteProvider>
              {children}
            </CommandPaletteProvider>
          </Providers>
          <Toaster richColors position="bottom-right" />
        </ThemeProvider>
      </body>
    </html>
  )
}
