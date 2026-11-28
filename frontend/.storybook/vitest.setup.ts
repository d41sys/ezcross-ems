import { MotionGlobalConfig } from 'framer-motion'

// Story tests assert on end states. Entrances would otherwise leave elements at opacity 0
// mid-animation: framer-motion ones (tab panels, overlays) and CSS ones (Radix menus and
// popovers use `animate-in` keyframes). The Storybook UI keeps full motion.
MotionGlobalConfig.skipAnimations = true

const style = document.createElement('style')
style.dataset.storyTests = 'no-motion'
style.textContent = `*, *::before, *::after {
  animation-duration: 0s !important;
  animation-delay: 0s !important;
  transition-duration: 0s !important;
  transition-delay: 0s !important;
}`
document.head.appendChild(style)
