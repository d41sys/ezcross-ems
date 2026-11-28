import { render } from "@testing-library/react"
import { describe, it, expect } from "vitest"
import { AuroraFx } from "@/components/ui/aurora-fx"

describe("AuroraFx", () => {
  it("renders with data-slot attribute", () => {
    const { container } = render(<AuroraFx style={{ width: 200, height: 100 }} />)
    expect(container.querySelector("[data-slot='aurora-fx']")).not.toBeNull()
  })

  it("renders bandCount blobs", () => {
    const { container } = render(<AuroraFx bandCount={3} style={{ width: 200, height: 100 }} />)
    const blobs = container.querySelectorAll("[data-aurora-blob]")
    expect(blobs).toHaveLength(3)
  })

  it("renders children inside z-10 wrapper", () => {
    const { getByText } = render(<AuroraFx><span>hello</span></AuroraFx>)
    expect(getByText("hello")).toBeInTheDocument()
  })
})
