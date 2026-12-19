# Agent Task Book — meta-pc-corp attic

Operational ledger for agent work — **mandatory tracking** (this book is its
own authorization under the Write Policy: agent-book writes are
pre-sanctioned and logged as `pre-sanctioned`). Chat-agnostic: ANY agent
from ANY chat writes through the shared CLI — `scripts/task_ledger.py` is
the single sanctioned mutation path; other tools may read but not validate.

## Conventions

- Row format: `- [status] [actor @ timestamp] title`
  - Statuses: `[ ]` open / `[>]` in flight (checkpointed) / `[x]` done
  - Timestamp: UTC `YYYY-MM-DD HH:MM`, stamped at creation (row headers are
    immutable)
- Checkpoint block under each in-flight row: `goal` / `decided` / `done` /
  `open` / `next` (single next step + executor) — two-space-indented
  `- key: value` lines.
- Compaction keeps the newest 20 closed rows live; overflow appends to
  `tasks/archive/<YYYY-MM>.md` (append-only, timestamped, never
  destructive). Open/in-flight rows NEVER archive.
- Privacy: every write passes the write-time `corp-attic` privacy gate
  (zero secrets + two-tier personal data — private-tier forms refuse here
  first; see `policies/privacy.md`).

## Tasks