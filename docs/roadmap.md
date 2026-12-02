# Roadmap

Direction: a governed, keyboard-first cockpit for Azure Container Apps. Order can change; releases are small.

| Step | What | Status |
| --- | --- | --- |
| Release safety | Split build and publish, pinned Actions, hash-locked build, SBOM and provenance, locked install folders, unpinned image flag | Released |
| Governance | Optional team policy file and a local action audit | In review |
| What changed? | Revision diff and an Express badge | Next |
| Evidence and AI | Evidence bundle for incidents; optional AI explanation (off by default, asks before sending) | Branch ready |
| Checkup | One A to F health grade shared by the TUI, CI and tools | Planned |
| Read-only MCP | `acapilot mcp`, governed by the team policy | Planned |
| Jobs view | Container Apps jobs and their executions | Planned |
| Safe rollout | Guided revision rollout with checks and rollback | Planned |

Not everything has been verified against a real Azure subscription; features that write (start, stop, environment
edits) should be tried on a non-production app first.
