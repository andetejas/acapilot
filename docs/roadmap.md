# Roadmap

Direction: a governed, keyboard-first cockpit for Azure Container Apps. Find what is wrong across the fleet, show the
evidence, and offer the safe next step. Order can change; releases are small.

## Shipped

| Area | What shipped | Version |
| --- | --- | --- |
| Release safety | Read-only build job and a separate publish job, SHA-pinned Actions, hash-locked build requirements, CycloneDX SBOM, signed build provenance, locked install folders, unpinned image flag | 0.1.20 |
| Governance | Optional team policy file (read-only environments, shell, AI) that can only restrict, and a local action audit (`acapilot audit`, `:audit`) with intent-before-action logging | 0.1.21 |
| Optional AI explanation | Off by default, asks before sending sanitised evidence, Ollama or Groq, blockable by team policy, never takes actions | 0.1.28 |
| Release resilience | Manual release trigger, tag-push retry, recovery of a release commit that lost its tag | 0.1.29 |
| Public repository | Rulesets for `main` and `v*` tags, secret scanning, private vulnerability reporting, signature check in CI and as a commit hook, CodeQL, Scorecard, README tech stack | 0.1.29 |

## Next

| Step | What | Why first |
| --- | --- | --- |
| What changed? | Revision diff (image, environment, scale, probes, ingress) with "newest vs last healthy" as the default, and an Express badge | The first question in any incident |
| Evidence bundle | One key to export masked findings and evidence as markdown and JSON | Reuses the AI evidence code; hands clean facts to a ticket or the portal |
| Checkup | One A to F health grade and `acapilot checkup --json` for CI | Same rules in the TUI and in a pipeline |

## Later

| Step | What |
| --- | --- |
| Read-only MCP | `acapilot mcp`, governed by the team policy and the audit log (the policy already has `[mcp]` settings) |
| Jobs view | Container Apps jobs and their executions |
| Plugins | User commands bound to keys with the selected app, resource group and environment |
| Investigation cockpit | Timeline, error groups, traces, "changed shortly before errors" |
| Safe rollout | Revision activation, traffic split and one-key rollback, with checks, confirmation and audit |
| Distribution | PyPI and pipx, Authenticode signing, Linux and macOS binaries |
| Quality | A type checker in CI; review of the broad `except Exception` handlers |

## Decided against

- Azure OpenAI with Entra ID for AI explanation (not built; Ollama and Groq cover the local and hosted cases).
- Agent actions without a person approving them.
- Switches that turn off TLS verification.

## Limits you should know

- The team policy and the audit log live in your own profile. They are guardrails against mistakes, not enforcement;
  Azure RBAC and Azure Policy remain the real access control.
- Not everything has been verified against a real Azure subscription. Start/stop, environment edits, Log Analytics
  response shapes, detectors and Express detection should be tried on a non-production app first.
