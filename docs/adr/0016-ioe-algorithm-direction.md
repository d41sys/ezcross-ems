# 0016. Provide Algorithms to the IoE Platform, Not the Reverse

## Status

Accepted. Resolves [#10](https://github.com/d41sys/ezcross-ems/issues/10).

## Context

[ADR 0006](0006-separate-ioe-platform-from-ezcross-ems.md) separates the TU/e research EMS from the consortium IoE platform. IoE already hosts the consortium algorithms. [ADR 0014](0014-system-architecture-agreed.md) accepted the EMS structure but left the direction of algorithm integration open.

## Decision

ezcross-ems may publish validated TU/e algorithms for the IoE platform to run through its partner contract. The EMS workbench runs local engines; it does not submit jobs to IoE or expose IoE's other partner algorithms as local providers. Importing a demo-site dataset, where available, is a separate data operation and does not change the algorithm direction. The two applications never share a database.

## Consequences

The model's C6 describes publishing an algorithm, not running a partner job. The EMS job runner does not need an IoE provider. Publication is an integration boundary, not a requirement to add a live connection or duplicate algorithms in this repository. Local workbench operation does not depend on IoE being reachable.
