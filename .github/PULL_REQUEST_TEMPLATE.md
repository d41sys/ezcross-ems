## What & why

Closes #

## Changes

- 

## Verification

<!-- Name the issue criterion you checked, the steps or focused command you ran, and the result. List relevant checks you did not run and why. -->
<!-- For UI changes, exercise the flow in the running app with sample data. Include a screenshot or clip when it helps the reviewer see the result. -->
<!-- For changes that are hard to undo, name what could break and link the decision from the issue or ADR. -->

## Checklist

- [ ] Business logic in `services/`, not endpoints
- [ ] Type hints / no `any`; Pydantic schemas for API inputs
- [ ] Auth + ownership checks on protected endpoints
- [ ] Docs updated if behavior changed
