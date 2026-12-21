# Personalization — attic section guide

Always-consulted agent personalization (v1.2 §E / s5): communication style,
standing instructions, favorite tools & recipes. **LOCAL WORKING STATE** —
gitignored, never pushed (the hive-push second filter excludes
`personalization/**` and refuses visibly if the section ever enters a pushed
set); never indexed into recall.

## Taxonomy (pages)

- **communication style** — how the agent should communicate (tone, length, format).
- **standing instructions** — recurring user directives that outlive single tasks.
- **tools & recipes** — favorite tools, verified recipes, preferred workflows.

Starter page: `preferences.md` (all three sections in one page). Pages MAY be
split by taxonomy (e.g. `style.md`, `instructions.md`, `tools.md`) on explicit
user instruction — the caps are per page and for the section total alike.

## Conventions

- Knowledge-like frontmatter: `kind: personalization` +
  `last_verified: YYYY-MM-DD`. Compaction orders pages by `last_verified`
  (oldest first; a missing/invalid date sorts as oldest, then by name —
  deterministic).
- **Size budget (operator-binding — spec §5.2, annotation 4):**
  **120 lines per page (~6 KB); section total ≤ 360 lines (~18 KB ≈ 3 pages).**
  Justification: the preload is mandatory at EVERY agent entry — it must fit
  one grounding read alongside the active agent tasks and the Write-Policy
  state without squeezing the working budget; 3 pages map exactly onto the
  taxonomy; ~6 KB keeps a page inside the recall spot-read scale.
  Line counting = `len(text.splitlines())` of the whole file (frontmatter
  included); caps are inclusive (120 passes, 121 refuses).
- **Updates ONLY on explicit user instruction**, through the validating CLI
  (task_ledger conventions):
  `python .attic/scripts/pref_ledger.py set --page <name> (--text "..." | --content-file <f>) --personalization`
  — the dedicated `--personalization` flag IS the authorization (the
  `ATTIC_ALLOW_WRITE` env override deliberately does NOT apply), every
  sanctioned write is logged, writes past a cap refuse honestly
  (`BUDGET_EXCEEDED` naming the cap), and the write-time `corp-attic` privacy
  gate refuses **`PRIVATE_PII` FIRST at the door** — personalization is where
  private data would naturally land, and private-tier forms (home address
  with apartment, private phones) are absolutely inadmissible here exactly
  like everywhere else (see `policies/privacy.md`).
- **Overflow:** `python .attic/scripts/pref_ledger.py compact --personalization`
  archives the oldest pages VERBATIM into
  `personalization/archive/<YYYY-MM>.md` (append-only, timestamped chunks,
  never destructive — the s3 tasks §3.5 mechanism family). Archived pages
  leave the live section; their content lives on in the archive forever.
- Reads (`pref_ledger.py list`) are FREE — the joint Orient preload reads
  these pages at every agent entry (see `AGENTS.md` working loop step 1),
  together with `tasks/agent.md` and `policies/work.md`.

## What enforces what (honest boundary)

- **CLI (enforceable core):** the write gate, budget caps, door privacy
  refusal, and compaction live in `pref_ledger.py` (+ the s2 Write-Policy
  machinery it consumes).
- **Hooks (cooperative):** the s2 Write-Policy decision class denies raw
  Edit/Write into this section under `Write Policy: deny` (it is NOT Green).
- **Manuals/skill (advisory):** the preload is a codified discipline — an
  agent that skips its own manual skips the preload; hooks can remind, never
  force (spec §5.5).
