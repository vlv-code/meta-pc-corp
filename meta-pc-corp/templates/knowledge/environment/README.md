# Environment Knowledge

Store workstation baseline notes, runtime versions, proxy/certificate quirks, and platform details here.

## Source Recipe Example

```yaml
---
kind: source-recipe
source: example.invalid
refresh_tool: tools/scripts/example_refresh.py
read_only: true
ttl_days: 30
last_verified: 2026-12-17
---
```
