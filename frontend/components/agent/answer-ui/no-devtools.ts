/**
 * `@openuidev/react-lang` puts its own inspector on every page in development. This is the flag it sets
 * once it has done so. Import this file before the package.
 */
Reflect.set(globalThis, Symbol.for('openui.devtools.autoMount'), true)
