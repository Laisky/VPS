# BroadcastChannel (B1)

`b1.env` contains nonsecret presentation settings for the public notes site.
The upstream application uses these variables for the public channel name,
social links, locale, display options and HTML inserted in the public pages.
The current HTML snippets were verified on the publicly served notes site;
there are no API credentials in this configuration, so no vault item is
needed. Other secret-backed B1 services remain separately configured.

The host-wide Compose interpolation requires the B1 credential launcher even
for this nonsecret service. Run from the VPS root:

```sh
./scripts/vps-compose b1 --dry-run create channel_boardcast
./scripts/vps-compose b1 up -d --no-deps channel_boardcast
```

The configured production image is the upstream project, not the personal
fork build. For an approved upstream refresh use `./scripts/vps-compose b1 pull
channel_boardcast`, then the scoped command above. Do not replace it with a
fork image implicitly.

Do not add credentials to this public envfile. If a future version introduces
private credentials, put them in the 1Password configs vault and add op
references. Existing service ports/settings are preserved; no volume or data
migration is needed.
