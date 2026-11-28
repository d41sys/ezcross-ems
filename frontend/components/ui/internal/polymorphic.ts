/**
 * Tag for polymorphic `as` props on DS primitives (Text, Stack): HTML elements only.
 *
 * Not `React.ElementType`: @react-three/fiber adds three.js elements (`mesh`, `primitive`…) to
 * JSX.IntrinsicElements, and the props of that widened union collapse to `never`.
 */
export type AsElement = keyof HTMLElementTagNameMap
