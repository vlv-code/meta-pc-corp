# Infrastructure Knowledge

Store host topologies, network diagrams, service inventory notes, and live-query recipes here.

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
