# B1 Glider native-config migration

B1's four Glider instances use tracked native config under configs/b1/glider;
private listener and individual forward URI values use canonical glider-b1 fields. The three legacy chains (SG, ISP and WARP) must
not be recreated until each configured upstream works from B1 and a request
through its existing proxy succeeds.
Historical commented examples (which may contain obsolete credentials) are not
published; all active directives and their order are preserved. The versioned image
ppcelery/glider:0.16.3-vault.1 (same upstream Glider version as old image)
was published and validated against the exact old live image; it materializes
the config only on required container tmpfs and unsets it before exec. Docker
metadata still contains the environment and must not be logged.

```sh
./scripts/vps-compose b1 config --quiet
./scripts/vps-compose b1 pull glider
./scripts/vps-compose b1 up -d --no-deps --no-build --pull never glider
```

The example selects direct Glider only. For each other chain, verify that
its config exactly matches the existing file, record a positive live baseline,
and check current connections before recreating that service alone. Recheck
client authentication and successful upstream content immediately after
cutover. Never recreate any of the three held chains in a bulk release.
Preserve previous image and private file for rollback. No port, network, DNS,
restart or logging option changes. The Home Glider services are separate.
