# User Task Book — meta-pc-corp attic

The user's task book. Agents write **ONLY** on explicit user instruction:
the CLI requires the dedicated `--user-book` flag (explicit-flag-only — the
`ATTIC_ALLOW_WRITE` env override deliberately does NOT apply to this book),
and every sanctioned write is logged. Reads remain free.

## Conventions

- Row and checkpoint conventions mirror `agent.md` (`- [status] [actor @
  timestamp] title`; statuses `[ ]` open / `[>]` in flight / `[x]` done;
  goal / decided / done / open / next under in-flight rows).
- Compaction keeps the newest 20 closed rows live; overflow appends to
  `tasks/archive/<YYYY-MM>.md` (append-only, timestamped, never
  destructive). Open/in-flight rows NEVER archive.
- Privacy: every write passes the write-time `corp-attic` privacy gate
  (see `policies/privacy.md`).

## Tasks