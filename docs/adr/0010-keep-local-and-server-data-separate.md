# 0010. Keep Local and Server Data Separate

Data on a researcher's computer and data on the lab server stay separate. The app connects to one or the other; nothing is synchronised. Decided by the owner on 2026-11-12.

## Context

ADR 0009 runs the platform both on a researcher's computer and on a lab server. That left open how the data in the two places relate.

Two options were put to the owner:

1. *Separate*: the app connects to a local install or to the lab server, and each keeps its own data. JupyterLab Desktop and Goose work this way.
2. *Synchronised*: local work is copied to the server and back. Two databases have to be kept in step, with conflict handling when both change.

The owner chose separate. The reasons were not recorded.

## Decision

- A local install and the lab server each own their data: database, dataset files and experiment records.
- The app is connected to one of them at a time.
- No synchronisation is built.

## Consequences

- Rules out: offline editing that later merges into the server, and shared workspaces that span both places.
- Moving work between the two places, if needed, is an explicit export and import, not a background copy. Whether to build export and import is not decided.
- Sign-in can differ: a local install has one user; the lab server has many (issue #211).
