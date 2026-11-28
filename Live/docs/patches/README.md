# Historical Patch Notes — Not Current Design

## Read this first

These files are a historical changelog documenting patches applied over time. They are not current design documentation, and several describe work that was later reverted, superseded, or never wired into the application.

## What these files measure

- 204 patch notes exist across the two directories.
- 72 of those 204, which is 35 percent, are remedial: their filenames contain fix, hotfix, repair, restore, revert, guard, workaround, or fallback.
- 8 of the patches fix a self-test rather than fixing the code that the test covers.
- One feature, patch 36, required 20 sequential patches.
- Patch 37 required 13 sequential patches.
- Patch 34 required 10 sequential patches.

## Where current design lives

- `AGENTS.md` and `CLAUDE.md` at the repository root hold the development rules.
- `docs/` at the repository root holds design docs.
- The project knowledge vault (outside the repo, see `CLAUDE.md`) holds the architecture, roadmap, and subsystem explanations.

## Do not delete these files

These files are the evidence base for how the codebase reached its current condition, and the measurements listed above depend on them existing.
