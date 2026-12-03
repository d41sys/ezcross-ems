# Architecture

> **Status: agreed by the owner on 2026-11-18** ([ADR 0014](../adr/0014-system-architecture-agreed.md)). The model describes responsibilities, not products. No technology is named in it; the technology per block is not decided.

The architecture is written as a SysML v2 model in [model/ezcross-platform.sysml](model/ezcross-platform.sysml). The model is the source of truth. The reasoning behind the structure is in [system-architecture.md](system-architecture.md).

The diagrams on this page are drawn by hand from the model. Each has an editable source (`diagrams/architecture-*.html`). When the model changes, they must be redrawn; nothing checks them. The tree views that `scripts/sysml-check.sh` generates from the model are listed [at the end](#generated-tree-views).

How to read them (click a diagram to open it at full size):

| Drawn as | Meaning |
|---|---|
| Box inside a labelled area | "is made of": the area's block contains that box |
| Area labelled `NAME · KINDS` | "is a kind of": each box inside is a kind of `NAME` |
| Solid arrow | A `connect` line in the model, named by its port |
| Dashed arrow | A link the model does not connect: the ports match but there is no `connect`, or (IoE platform only) there is no port yet |
| Dashed box | Optional, used but not owned, or without any link in the model; the legend says which |

## System overview

[![System overview: clients, platform services, LLM provider and IoE platform](diagrams/architecture-overview.svg)](diagrams/architecture-overview.svg)

Left out of this view: access control, scheduler, site model rules, local supervisor and sign-in gateway. The dashed `PUBLISH` link shows the direction agreed in [ADR 0016](../adr/0016-ioe-algorithm-direction.md), not a runtime connection.

## Context and clients

[![Context and clients: client kinds, deployment kinds, LLM provider and IoE platform](diagrams/architecture-context.svg)](diagrams/architecture-context.svg)

## Deployments

[![Deployments: a researcher's computer and a lab server, each with the same platform services](diagrams/architecture-deployments.svg)](diagrams/architecture-deployments.svg)

`LocalDeployment` and `ServerDeployment` are both kinds of `Deployment`, and both contain the same `PlatformServices`. This is how the model records the decision to run locally and on a lab server. The model connects no client to either deployment, so every arrow here is dashed. The sign-in gateway has no port in the model, so it is drawn without a connection.

## Platform services

[![Platform services: eight services and the six connections between them](diagrams/architecture-services.svg)](diagrams/architecture-services.svg)

Access control has no connection in the model, so it is drawn without one.

## Workbench

[![Workbench: five panels, the site model rules it uses, and its two ports](diagrams/architecture-workbench.svg)](diagrams/architecture-workbench.svg)

## Algorithm providers and stores

[![Algorithm providers and stores: the local engines and three stores](diagrams/architecture-providers-and-stores.svg)](diagrams/architecture-providers-and-stores.svg)

The local engines are kinds of `AlgorithmProvider`, so the job runner uses the same contract for each. IoE is not a provider to that runner.

## What else the model holds

- **Items** (`Items` package): what flows or is stored, such as `SiteModel`, `Dataset`, `RunRequest` and `ProgressEvent`.
- **Ports** (`Interfaces` package): the contracts between blocks, such as `ApiPort`, `ToolPort` and `AlgorithmPort`.
- **Connections** inside `PlatformServices`: which port is wired to which.
- **Requirements** (`Requirements` package): `D1` and `D2` are decided ([ADR 0009](../adr/0009-run-locally-and-on-a-lab-server.md), [ADR 0010](../adr/0010-keep-local-and-server-data-separate.md)); `C1` to `C6` are the capabilities asked for; `P1` to `P5` are proposed design rules, not agreed.

## Checking the model

```sh
scripts/sysml-check.sh
```

The script parses and validates the model with the OMG SysML v2 pilot implementation (release 2026-09.1) and exits with an error if the model has one. Diagrams are laid out by PlantUML's built-in engine, so Graphviz is not needed.

Known limit: the interconnection view (internal block diagram) does not lay out correctly with the built-in engine, so it is not generated. Install Graphviz and add an `Interconnection` line to the script if you need it.

Known limit: a diagram can come out with a slightly different layout from the same model. The earlier, wider diagrams did this about 1 run in 4; the current ones did not in 14 runs. If a diagram changes although its blocks did not, revert that file.

## Generated tree views

`scripts/sysml-check.sh` also draws these from the model. Do not edit them by hand. They are the SysML v2 form of a block definition diagram and show every port:
[context and clients](diagrams/bdd-context.svg), [deployments](diagrams/bdd-deployments.svg), [platform services](diagrams/bdd-services.svg), [workbench](diagrams/bdd-workbench.svg), [algorithm providers and stores](diagrams/bdd-providers-and-stores.svg).

| Notation | Meaning |
|---|---|
| Box marked `«part def»` | A block: one responsibility |
| Box marked `«part»` | A use of a block inside another block, with how many (`[*]`, `[1..*]`, `[0..1]`) |
| Line with a filled diamond | "is made of" |
| Arrow with a hollow triangle | "is a kind of" |
| Dotted arrow with a hollow triangle | "is defined by": links a use to its block |
| Line under `ports` inside a box | A connection point; `~` marks the receiving side, `^` marks one that comes from the block's definition |
| Name in italics | Abstract: only its kinds exist |
