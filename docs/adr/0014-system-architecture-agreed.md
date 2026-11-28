# 0014. The System Architecture Is Agreed

The owner accepted the system architecture on 2026-11-18, without requesting changes. The structure in the SysML model is now the agreed basis for the platform issues (#198).

## Context

The architecture was written as a draft: a SysML v2 model ([model/ezcross-platform.sysml](../architecture/model/ezcross-platform.sysml)), the diagrams drawn from it ([architecture/README.md](../architecture/README.md)), and the reasoning in [system-architecture.md](../architecture/system-architecture.md) sections 1 to 3. Issue #198 asked the owner to accept it or list what has to change.

The owner's words were "I accept the architecture". The reasons were not recorded.

## Decision

The agreed structure is the SysML model and the diagrams drawn from it. The Mermaid sketch in `system-architecture.md` section 1 is older background and differs from the model in two links (IoE platform to the application API; workbench to sign-in). Where they differ, the model is what was agreed.

Agreed:

- The blocks of the model and what each is made of: clients, workbench, platform services, algorithm providers, stores, deployments and the systems around them.
- The six connections inside `PlatformServices`.
- The capabilities `C1` to `C6`, next to `D1` and `D2`, which were already decided (ADR 0009, ADR 0010).

Not part of this decision:

- The proposed design rules `P1` to `P5` in the model. The acceptance did not name them, so they stay marked as proposals.
- The design choices in `system-architecture.md` section 5, including the technology per block (#202).
- The direction of the IoE link (#200).

## Consequences

- Later issues build on this structure. A change to a block or a connection now needs a change to the model and a new decision record.
- The model has gaps that were accepted as they are. Each is drawn as a dashed line or box in the diagrams:
  - Access control has no connection to any other service (#211).
  - The sign-in gateway has no port (#230).
  - No client is connected to a deployment.
  - The IoE platform has no port (#200).
- Still open before building starts: #200, and #202 with the tests it waits for (#204, #207).
