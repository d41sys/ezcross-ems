import Link from 'next/link'
import { Button, Card, Text } from '@/components/ui'

export default function NotFound() {
  return (
    <div className="min-h-screen bg-(--surface-canvas) flex items-center justify-center p-4">
      <Card className="max-w-md w-full p-8 text-center">
        <Text size="4xl" className="text-numeric font-bold text-(--text-muted) mb-2" aria-hidden="true">
          404
        </Text>
        <Text as="h1" variant="title" className="mb-2">
          Page not found
        </Text>
        <Text size="sm" tone="soft" className="mb-6">
          The page you&apos;re looking for doesn&apos;t exist or has been moved.
        </Text>
        <div className="flex flex-col sm:flex-row gap-3 justify-center">
          <Button asChild>
            <Link href="/">Back to home</Link>
          </Button>
          <Button asChild variant="outline">
            <Link href="/dashboard">Go to dashboard</Link>
          </Button>
        </div>
      </Card>
    </div>
  )
}
