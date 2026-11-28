import { render } from "@testing-library/react"
import { describe, it, expect } from "vitest"
import { CrtFx } from "@/components/ui/crt-fx"

describe("CrtFx", () => {
  it("renders data-slot attribute", () => {
    const { container } = render(<CrtFx />)
    expect(container.querySelector("[data-slot='crt-fx']")).not.toBeNull()
  })

  it("renders scanline overlay div", () => {
    const { container } = render(<CrtFx scanlineOpacity={0.1} />)
    expect(container.querySelector("[data-crt-scanlines]")).not.toBeNull()
  })

  it("renders vignette div when vignette=true", () => {
    const { container } = render(<CrtFx vignette />)
    expect(container.querySelector("[data-crt-vignette]")).not.toBeNull()
  })

  it("does not render vignette div when vignette=false", () => {
    const { container } = render(<CrtFx vignette={false} />)
    expect(container.querySelector("[data-crt-vignette]")).toBeNull()
  })

  it("renders children", () => {
    const { getByText } = render(<CrtFx><span>monitor</span></CrtFx>)
    expect(getByText("monitor")).toBeInTheDocument()
  })
})
