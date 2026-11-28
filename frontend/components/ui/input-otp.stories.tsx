import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import {
  InputOTP,
  InputOTPGroup,
  InputOTPSlot,
  InputOTPSeparator,
  OtpInput,
} from './input-otp'
import { Text } from './text'

const meta: Meta<typeof InputOTP> = {
  title: 'Primitives/Inputs/InputOTP',
  component: InputOTP,
  parameters: {
    layout: 'centered',
  },
}

export default meta
type Story = StoryObj<typeof InputOTP>

export const SixDigits: Story = {
  render: () => (
    <div className="flex flex-col items-center gap-3 p-4">
      <Text variant="eyebrow">Grid Operator 2FA Verification</Text>
      <InputOTP maxLength={6} defaultValue="492105">
        <InputOTPGroup>
          <InputOTPSlot index={0} />
          <InputOTPSlot index={1} />
          <InputOTPSlot index={2} />
        </InputOTPGroup>
        <InputOTPSeparator />
        <InputOTPGroup>
          <InputOTPSlot index={3} />
          <InputOTPSlot index={4} />
          <InputOTPSlot index={5} />
        </InputOTPGroup>
      </InputOTP>
    </div>
  ),
}

export const FourDigits: Story = {
  render: () => (
    <div className="flex flex-col items-center gap-3 p-4">
      <Text variant="eyebrow">Substation Access PIN</Text>
      <InputOTP maxLength={4} defaultValue="8271">
        <InputOTPGroup>
          <InputOTPSlot index={0} />
          <InputOTPSlot index={1} />
          <InputOTPSlot index={2} />
          <InputOTPSlot index={3} />
        </InputOTPGroup>
      </InputOTP>
    </div>
  ),
}

export const StandaloneOtpInput: Story = {
  render: () => (
    <div className="flex flex-col items-center gap-3 p-4">
      <Text variant="eyebrow">EPEX Spot API Key Verification</Text>
      <OtpInput length={4} />
    </div>
  ),
}

export const Disabled: Story = {
  render: () => (
    <div className="flex flex-col items-center gap-3 p-4">
      <InputOTP maxLength={4} disabled defaultValue="1234">
        <InputOTPGroup>
          <InputOTPSlot index={0} />
          <InputOTPSlot index={1} />
          <InputOTPSlot index={2} />
          <InputOTPSlot index={3} />
        </InputOTPGroup>
      </InputOTP>
    </div>
  ),
}
