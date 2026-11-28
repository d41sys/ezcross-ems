# 0009. The Platform Runs Both on a Researcher's Computer and on a Lab Server

The ezcross-ems platform runs in two places: on a researcher's own computer and on a shared lab server. Decided by the owner on 2026-11-12.

## Context

The platform needed a decision on where it runs before its architecture could be drawn. ADR 0008 describes a macOS desktop app and supersedes ADR 0005; the existing deployment is a web app on a server.

This record does not change ADR 0008. Whether its window (`emswin`) stays, or is replaced by another shell, is a separate open question.

Three options were put to the owner: on each researcher's computer only, on a lab server only, or both. The owner chose both. The reasons were not recorded.

## Decision

- The platform runs both locally and on a lab server.
- The same services are used in both places. In the architecture model (`docs/architecture/model/ezcross-platform.sysml`) this is one `PlatformServices` block inside two kinds of `Deployment`.

## Consequences

- A researcher's computer needs something that starts and stops the services (`LocalSupervisor`). The lab server needs sign-in in front of them (`SignInGateway`).
- Every service has to work without the other deployment being reachable.
- One question stays open: whether local data and server data stay separate or are synchronised. That is a separate decision.
