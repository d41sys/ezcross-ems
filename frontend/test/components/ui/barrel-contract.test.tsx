import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  Checkbox,
  Alert,
  EmptyState,
  Input,
  Kbd,
  Progress,
  Skeleton,
  Spinner,
  Stack,
  Switch,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Textarea,
} from '@/components/ui'

describe('ui barrel contract', () => {
  it('renders provider-free primitives from the public barrel', () => {
    render(
      <Stack gap={4}>
        <Stack direction="row" align="center" gap={3}>
          <Button>Save</Button>
          <Badge>Ready</Badge>
          <Kbd>K</Kbd>
        </Stack>
        <Stack gap={3}>
          <Input aria-label="Name" />
          <Textarea aria-label="Description" />
          <Checkbox aria-label="Enabled" />
          <Switch ariaLabel="Active" isChecked={false} onToggle={() => {}} />
          <Progress value={50} />
          <Skeleton aria-label="Loading preview" />
          <Spinner aria-label="Loading" />
        </Stack>
        <Stack columns={{ base: 1, md: 2 }} gap={4}>
          <Card>
            <CardHeader>
              <CardTitle>Card title</CardTitle>
            </CardHeader>
            <CardContent>Card content</CardContent>
          </Card>
          <EmptyState title="Nothing yet" description="Create an item to get started." />
          <Alert variant="danger" description="Something failed" />
        </Stack>
        <Tabs defaultValue="one">
          <TabsList>
            <TabsTrigger value="one">One</TabsTrigger>
          </TabsList>
          <TabsContent value="one">Tab panel</TabsContent>
        </Tabs>
      </Stack>,
    )

    expect(screen.getByRole('button', { name: 'Save' })).toBeInTheDocument()
    expect(screen.getByText('Ready')).toBeInTheDocument()
    expect(screen.getByText('Card title')).toBeInTheDocument()
    expect(screen.getByText('Tab panel')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Something failed')
  })
})
