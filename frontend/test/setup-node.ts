// Node-safe Vitest setup for DOM-free unit tests under test/lib/.
// Force UTC timezone and en-US locale for deterministic date/time formatting.
process.env.TZ = 'UTC'
process.env.LANG = 'en_US.UTF-8'
process.env.LC_ALL = 'en_US.UTF-8'
