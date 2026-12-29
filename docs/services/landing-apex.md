# Public landing apex

Go Ramjet now supports the independent landing site (Laisky/go-ramjet #138).
The VPS apex vhost and public host metadata are the only activation changes.
No new secret, certificate, DNS record, private repository, service or port
is required. The existing certificate and shared SPA ingress are reused.

## Compatibility and boundary

- HTTPS laisky.com/, its local favicon, and content-hashed bundled asset files under /assets/ are the only new
  public read-only SPA paths. Plain HTTP for those paths redirects to HTTPS.
- All other historical apex paths, including Blog article and old favicon
  URLs, still redirect to the existing Blog domain with the original URI.
  Missing generated assets also fall back to the original Blog redirect;
  ordinary legacy /assets/ paths are not proxied.
- Existing subdomains, wildcard fallback, and exact Blog/Chat/CV/application
  vhosts are unchanged. Nonpublic diagnostic paths remain denied.
- No application API is routed through the apex. Public page requests do
  not forward ambient Cookie or Authorization headers to the shared SPA.
- The landing site metadata is a literal nonsecret exact-host entry in the
  existing typed settings template. Existing entries and vault mappings
  stay unchanged.

## Qualification and operator handoff

The native isolated regression reconstructs the original apex wildcard
redirect and then uses the actual candidate vhost with a disposable
loopback upstream and self-signed test certificate. It checks root, local
icon and asset GET/HEAD, legacy redirect URI, wildcard subdomain, denied
POST/diagnostics and no application API forwarding; verifies the original
request Host and stripping of ambient credentials. Frozen historical
route digests verify all non-target route lines. The existing typed settings
and Compose fixture tests validate the same secret-reference transport.

Before activating, verify the merged Go Ramjet image is current and
healthy, all applicable VPS checks are green, and approved generated
configuration validates without touching credential values or unrelated
services. Preserve the current configuration and rollback reference.
Apply only the targeted approved configuration using the existing release
procedure; the page becomes public only after both the exact-host metadata
and apex ingress are active. Verify normal HTTPS root serves the landing
site, its bundled icon/assets load and all legacy apex paths plus established
public subdomains retain behavior. Verify ordinary error-only telemetry
policy without generating real telemetry events. If any unrelated behavior
changes, restore the previous configuration first and investigate offline.

This source-only change does not itself activate a public site.
