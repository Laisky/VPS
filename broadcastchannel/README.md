# BroadcastChannel (B1)

`b1.env` contains nonsecret presentation settings for the public notes site.
The upstream application uses these variables for the public channel name,
social links, locale, display options and HTML inserted in the public pages.
The current HTML snippets were verified on the publicly served notes site;
there are no API credentials in this configuration, so no vault item is
needed. Other secret-backed B1 services remain separately configured.

```sh
docker compose -p vps -f b1-docker-compose.yml --dry-run create channel_boardcast
docker compose -p vps -f b1-docker-compose.yml up -d --no-deps channel_boardcast
```

Do not add credentials to this public envfile. If a future version introduces
private credentials, put them in the 1Password configs vault and add op
references. Existing service ports/settings are preserved; no volume or data
migration is needed.
