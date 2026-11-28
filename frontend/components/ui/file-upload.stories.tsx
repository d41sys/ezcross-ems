import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { FileUpload } from './file-upload'

const meta: Meta<typeof FileUpload> = {
  title: 'Components/FileUpload',
  component: FileUpload,
  parameters: {
    layout: 'centered',
  },
}

export default meta
type Story = StoryObj<typeof FileUpload>

export const ButtonVariant: Story = {
  render: () => (
    <div className="w-80 p-4">
      <FileUpload
        variant="button"
        accept=".csv,text/csv"
        inputLabel="Upload 15-minute load profile"
      >
        Upload Load Profile (.csv)
      </FileUpload>
    </div>
  ),
}

export const DropzoneVariant: Story = {
  render: () => (
    <div className="w-96 p-4">
      <FileUpload
        variant="dropzone"
        accept=".csv,.json,.xlsx"
        maxSize={50 * 1024 * 1024}
        multiple
        showFileList
        inputLabel="Import SCADA telemetry files"
      />
    </div>
  ),
}

export const Disabled: Story = {
  render: () => (
    <div className="w-80 p-4">
      <FileUpload
        disabled
        variant="button"
        inputLabel="Disabled file upload"
      >
        Upload Disabled (Locked Environment)
      </FileUpload>
    </div>
  ),
}
