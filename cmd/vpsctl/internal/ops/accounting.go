package ops

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/x509"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"strings"
)

var reviewedAccountingModel = []byte(`{
  "cap_drop": [
    "ALL"
  ],
  "environment": {
    "ACCOUNTING_ADDR": ":8080",
    "ACCOUNTING_AUTH_EMAIL_LOGIN_ENABLED": "false",
    "ACCOUNTING_AUTH_EMAIL_REGISTER_ENABLED": "false",
    "ACCOUNTING_AUTH_EMAIL_VERIFICATION_REQUIRED": "true",
    "ACCOUNTING_AUTH_EXTERNAL_SSO_AUTO_PROVISION_ENABLED": "true",
    "ACCOUNTING_AUTH_EXTERNAL_SSO_CALLBACK_URL": "https://accounting.laisky.com/api/v1/auth/sso/callback",
    "ACCOUNTING_AUTH_EXTERNAL_SSO_CLIENT_ID": "accounting",
    "ACCOUNTING_AUTH_EXTERNAL_SSO_ENABLED": "true",
    "ACCOUNTING_AUTH_EXTERNAL_SSO_LOGIN_URL": "https://sso.laisky.com/",
    "ACCOUNTING_AUTH_EXTERNAL_SSO_PUBLIC_KEY_PEM": "${VPS_RESOLVED_ACCOUNTING_SSO_PUBLIC_KEY_PEM:?Load canonical issuer public key}",
    "ACCOUNTING_AUTH_EXTERNAL_SSO_TOKEN_URL": "https://sso.laisky.com/sso/token",
    "ACCOUNTING_AUTH_PASSKEY_ENABLED": "false",
    "ACCOUNTING_AUTH_PASSKEY_RP_ID": "accounting.laisky.com",
    "ACCOUNTING_AUTH_PASSKEY_RP_ORIGIN": "https://accounting.laisky.com",
    "ACCOUNTING_AUTH_SESSION_COOKIE_SECURE": "true",
    "ACCOUNTING_AUTH_TOTP_ENABLED": "false",
    "ACCOUNTING_DATABASE_URL": "${VPS_RESOLVED_ACCOUNTING_DATABASE_URL:?Resolve dedicated Accounting database}",
    "ACCOUNTING_DEBUG": "false",
    "ACCOUNTING_ENABLE_PPROF": "false",
    "ACCOUNTING_OTEL_ENABLED": "false",
    "ACCOUNTING_OTEL_ENVIRONMENT": "production",
    "ACCOUNTING_OTEL_METRICS_ENABLED": "false",
    "ACCOUNTING_PERSISTENCE_DRIVER": "postgres",
    "ACCOUNTING_SECRET_KEY": "${VPS_RESOLVED_ACCOUNTING_SECRET_KEY:?Resolve Accounting encryption key}",
    "ACCOUNTING_TRUSTED_PROXIES": "172.19.0.1",
    "ACCOUNTING_WEB_DIST_DIR": "/app/web/dist",
    "APP_LOG_OTLP_ALLOW_PRIVATE_HTTP": "true",
    "APP_LOG_OTLP_ENDPOINT": "http://observability-edge:4319",
    "APP_LOG_OTLP_ENV": "production",
    "APP_LOG_OTLP_HOST": "b1",
    "APP_LOG_OTLP_TOKEN": "${VPS_RESOLVED_GO_FLUENTD_OTLP_TOKEN:?Resolve canonical B1 observability edge token}",
    "APP_TRACE_OTLP_ENABLED": "true"
  },
  "init": true,
  "logging": {
    "driver": "json-file",
    "options": {
      "max-file": "3",
      "max-size": "50m"
    }
  },
  "networks": {
    "default": null
  },
  "ports": [
    {
      "host_ip": "127.0.0.1",
      "mode": "ingress",
      "protocol": "tcp",
      "published": "18084",
      "target": 8080
    }
  ],
  "read_only": true,
  "restart": "unless-stopped",
  "security_opt": [
    "no-new-privileges:true"
  ],
  "stop_grace_period": "30s",
  "tmpfs": [
    "/tmp"
  ]
}
`)

func parseAccountingModel(raw []byte) (string, error) {
	var doc struct {
		Name     string
		Networks map[string]struct{ Name string }
		Services struct{ Accounting map[string]any }
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	if dec.Decode(&doc) != nil || dec.Decode(new(any)) != io.EOF || doc.Name != "vps" || doc.Networks["default"].Name != "vps_default" {
		return "", errors.New("Accounting Compose project not verified")
	}
	model := doc.Services.Accounting
	ref, ok := model["image"].(string)
	t, _ := FindTarget("b1", "accounting")
	if !ok || ValidateImage(t, ref) != nil {
		return "", errors.New("Accounting requires an exact immutable image")
	}
	delete(model, "image")
	var expected map[string]any
	if json.Unmarshal(reviewedAccountingModel, &expected) != nil || !reflect.DeepEqual(model, expected) {
		return "", errors.New("Accounting selected model differs from reviewed database, SSO and telemetry contract")
	}
	return ref, nil
}

func verifyAccountingContracts(root string) error {
	der, err := readIssuerPin(filepath.Join(root, "configs/b1/sso/issuer-public-key.pem"))
	if err != nil {
		return err
	}
	pub, err := x509.ParsePKIXPublicKey(der)
	if err != nil {
		return errors.New("Accounting issuer public key invalid")
	}
	if _, ok := pub.(ed25519.PublicKey); !ok {
		return errors.New("Accounting issuer must be Ed25519")
	}
	// The canonical contract files contain metadata and references only.
	for _, c := range []struct{ path, expected string }{
		{"configs/b1/accounting/sso-client.json", `{"redirect_uris":["https://accounting.laisky.com/api/v1/auth/sso/callback"],"legacy_token_redirect":"deny"}`},
		{"configs/b1/accounting/backup.json", `{"host":"postgre","port":5432,"user":{"$ref":"SECRET_USER"},"password":{"$ref":"SECRET_PASSWORD"},"database":"accounting","backup_file_prefix":"backup/postgre/prod/accounting/","backup_encryption_password":{"$ref":"SECRET_ARCHIVE_PASSPHRASE"}}`},
	} {
		path := filepath.Join(root, c.path)
		st, err := os.Lstat(path)
		if err != nil || !st.Mode().IsRegular() || st.Size() > 16<<10 {
			return errors.New("Accounting contract metadata not canonical")
		}
		raw, err := os.ReadFile(path)
		if err != nil {
			return errors.New("Accounting contract metadata unreadable")
		}
		var actual, expected any
		if json.Unmarshal(raw, &actual) != nil || json.Unmarshal([]byte(c.expected), &expected) != nil || !reflect.DeepEqual(actual, expected) {
			return errors.New("Accounting callback or encrypted backup metadata differs")
		}
	}
	return nil
}

func parseAccountingRuntime(raw []byte) error {
	var fields []json.RawMessage
	var ro, privileged bool
	var ports []struct{ HostIP, HostPort string }
	var mounts []struct{ Type string }
	var caps []string
	if json.Unmarshal(raw, &fields) != nil || len(fields) != 5 ||
		json.Unmarshal(fields[0], &ro) != nil || !ro ||
		json.Unmarshal(fields[1], &privileged) != nil || privileged ||
		json.Unmarshal(fields[2], &ports) != nil || len(ports) != 1 || ports[0].HostIP != "127.0.0.1" || ports[0].HostPort != "18084" ||
		json.Unmarshal(fields[3], &mounts) != nil || len(mounts) != 0 ||
		json.Unmarshal(fields[4], &caps) != nil || (len(caps) != 1 || !strings.EqualFold(caps[0], "ALL")) {
		return errors.New("running Accounting root/listener/mount/capability boundary not verified")
	}
	return nil
}

type AccountingPreflightEvidence struct {
	CanonicalModel      bool     `json:"canonical_model"`
	CanonicalContracts  bool     `json:"canonical_sso_and_backup_metadata"`
	RuntimeBoundary     bool     `json:"runtime_boundary"`
	Image               string   `json:"current_immutable_image,omitempty"`
	ImageSource         string   `json:"current_source_revision,omitempty"`
	NativeDatabaseReady bool     `json:"native_database_ready"`
	PublicShell         bool     `json:"public_shell"`
	ApplySupported      bool     `json:"apply_supported"`
	RemainingGates      []string `json:"remaining_gates"`
}

// Read-only evidence. The existence of an encrypted backup configuration does
// not prove that a backup ran or that it is decryptable and restorable.
func (e Engine) AccountingPreflight(ctx context.Context, source string, probe func(context.Context, string) error) (out AccountingPreflightEvidence, err error) {
	out.RemainingGates = []string{"independently verified encrypted quiescent backup and isolated restore", "dedicated role and encryption key continuity", "reviewed exact candidate schema and rollback compatibility", "authenticated SSO and real synthetic transaction acceptance", "no intervening writes before database restore"}
	t, _ := FindTarget("b1", "accounting")
	raw, err := e.readOnlySelectedModel(ctx, t, source)
	if err != nil {
		return
	}
	out.Image, err = parseAccountingModel(raw)
	if err != nil {
		return
	}
	out.CanonicalModel = true
	if err = verifyAccountingContracts(e.Root); err != nil {
		return
	}
	out.CanonicalContracts = true
	list, err := e.Status(ctx, t.Host, t.Service)
	if err != nil {
		return
	}
	current := list[0]
	if !healthy(current) || current.ImageRef != out.Image || !validConfigHash(current.ID) {
		return out, errors.New("running Accounting identity not verified")
	}
	meta, err := e.image(ctx, out.Image)
	if err != nil || meta.ID != current.Image {
		return out, errors.New("running Accounting immutable image/config identity not verified")
	}
	if validRevision(meta.SourceRevision) {
		out.ImageSource = meta.SourceRevision
	}
	raw, err = e.Runner.Run(ctx, false, "docker", "inspect", "--format", `[{{json .HostConfig.ReadonlyRootfs}},{{json .HostConfig.Privileged}},{{json (index .NetworkSettings.Ports "8080/tcp")}},{{json .Mounts}},{{json .HostConfig.CapDrop}}]`, current.ID)
	if err != nil {
		return
	}
	if err = parseAccountingRuntime(raw); err != nil {
		return
	}
	out.RuntimeBoundary = true
	if err = probe(ctx, accountingNative); err != nil {
		return
	}
	out.NativeDatabaseReady = true
	if err = probe(ctx, accountingPublic); err != nil {
		return
	}
	out.PublicShell = true
	return out, nil
}
