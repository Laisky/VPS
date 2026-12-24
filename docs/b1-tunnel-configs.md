# B1 tunnel config sources

The DERP server's generated identity belongs in host-local durable state, not
in the configs repository or in a second vault item. Preserve the existing
root-owned mode 0600 derper.conf byte-for-byte at /var/lib/derper/derper.conf,
under a root-owned mode 0700 parent. Verify the original live mounted identity
matches the source, retain a protected recovery copy, and create the new file
atomically without overwriting anything. Do not generate a new identity or
print its contents.

Trojan-Go and Hysteria already have three password fields in the configs
vault. Their native JSON source documents contain only those explicit vault
references and the existing non-secret settings. The existing
scripts/vps-compose b1 prepare-files command resolves the references as typed
JSON string values and writes private mode 0600 native files. It preserves
the contents and rejects ambiguous JSON, unresolved/partial references,
invalid UTF-8, symlinks, and unexpected existing file contents. A protected
existing file is never silently overwritten. Hysteria accepts JSON at its
existing server.yaml path; both installed images have been proven with real
isolated client/server authentication.

Do not recreate any tunnel until its replacement config exists, the existing
credential values and all native settings have been compared, and the exact
current image is available locally. These changes leave SWAG certificate
mounts untouched; coordinate the actual idle service window with the shared
SWAG certificate state migration to avoid unnecessary repeated restarts.
Preserve existing ports, network modes, DNS, TLS pair, image and all user
passwords. Do not force a restart while clients are connected.

Tests:
- test_vps_materialize.py verifies complete literal JSON value escaping,
  duplicate/path/malformed input refusal and private atomic no-clobber.
- test_b1_tunnel_vault.py verifies unchanged service models and reference
  contracts. Set TUNNEL_ENGINE_TEST=1 for exact cached image tests (Docker,
  OpenSSL, curl and local nsenter required). They run in isolated network-none
  namespaces with synthetic passwords and certificates, check correct and
  incorrect authentication and generated DERP identity persistence. No live
  traffic or credentials are used.
