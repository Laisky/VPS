# B1 Glider native-config migration

The healthy direct B1 Glider instance retains its native configuration
byte for byte in canonical component item glider-b1. The other three
instances have preexisting upstream failures, so their live and desired
configuration remains untouched until independently qualified. The full native config may contain credentials and private proxy
topology, so it is not committed. The versioned image
ppcelery/glider:0.16.3-vault.1 (same upstream Glider version as old image)
was published and validated against the exact old live image; it materializes
the config only on required container tmpfs and unsets it before exec. Docker
metadata still contains the environment and must not be logged.

```sh
./scripts/vps-compose b1 config --quiet
./scripts/vps-compose b1 pull glider
./scripts/vps-compose b1 up -d --no-deps --no-build --pull never glider
```

Select only direct glider. Check current connections and native proxy
requests before cutover; no bulk recreation. The held instances are not
affected by this PR.
Preserve previous image and private file for rollback. No port, network, DNS,
restart or logging option changes. The Home Glider services are separate.
