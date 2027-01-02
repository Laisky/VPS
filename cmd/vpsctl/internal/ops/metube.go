package ops

import (
	"context"
	"crypto/x509"
	"encoding/json"
	"encoding/pem"
	"errors"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"strings"
	"syscall"
)

// Reviewed unresolved Compose model, excluding the immutable image identity.
var reviewedMeTubeModel = []byte(`{
  "cap_drop": [
    "ALL"
  ],
  "cpus": 2,
  "environment": {
    "ALLOW_PRIVATE_ADDRESSES": "false",
    "ALLOW_YTDL_OPTIONS_OVERRIDES": "false",
    "CHOWN_DIRS": "false",
    "DELETE_FILE_ON_TRASHCAN": "true",
    "ENABLE_ACCESSLOG": "false",
    "LOGLEVEL": "WARNING",
    "MAX_CONCURRENT_DOWNLOADS": "2",
    "TENANT_ROOT": "/tenant",
    "TENANT_SCOPED_KEYS": "true",
    "TENANT_SCOPED_SSO_PUBLIC_KEY_FILE": "/run/metube/scoped.pem",
    "TENANT_SSO_CALLBACK": "https://yt.laisky.com/auth/sso/callback",
    "TENANT_SSO_PUBLIC_KEY_FILE": "/run/metube/ordinary.pem",
    "UMASK": "077",
    "YTDL_OPTIONS": "{}"
  },
  "healthcheck": {
    "interval": "30s",
    "retries": 3,
    "start_period": "20s",
    "test": [
      "CMD",
      "curl",
      "-fsS",
      "http://localhost:8081/auth/sign-in"
    ],
    "timeout": "5s"
  },
  "logging": {
    "driver": "json-file",
    "options": {
      "max-size": "10m"
    }
  },
  "mem_limit": "1g",
  "networks": {
    "default": null
  },
  "pids_limit": 256,
  "ports": [
    {
      "host_ip": "100.69.166.78",
      "mode": "ingress",
      "protocol": "tcp",
      "published": "22081",
      "target": 8081
    }
  ],
  "restart": "unless-stopped",
  "security_opt": [
    "no-new-privileges:true"
  ],
  "stop_grace_period": "30s",
  "tmpfs": [
    "/downloads:size=1m,uid=1000,gid=1000,mode=0700"
  ],
  "user": "1000:1000",
  "volumes": [
    {
      "bind": {
        "create_host_path": false
      },
      "source": "/var/lib/metube-tenants",
      "target": "/tenant",
      "type": "bind"
    },
    {
      "bind": {
        "create_host_path": false
      },
      "read_only": true,
      "source": "{ROOT}/configs/home/metube/sso-ordinary-public.pem",
      "target": "/run/metube/ordinary.pem",
      "type": "bind"
    },
    {
      "bind": {
        "create_host_path": false
      },
      "read_only": true,
      "source": "{ROOT}/configs/home/metube/sso-scoped-public.pem",
      "target": "/run/metube/scoped.pem",
      "type": "bind"
    }
  ]
}`)

const metubeTenantRoot = "/var/lib/metube-tenants"
const metubePublic = "https://yt.laisky.com/auth/sign-in"

// Exact immutable release identity is independent of its optional human-readable tag.
// Only internal existing Compose references may contain tag@digest.
func metubeDigest(ref string) (string, error) {
	t, _ := FindTarget("home", "metube")
	if ValidateImage(t, ref) == nil {
		return ref, nil
	}
	prefix := t.Repository + ":"
	if !strings.HasPrefix(ref, prefix) {
		return "", errors.New("unqualified MeTube image")
	}
	tag, digest, ok := strings.Cut(strings.TrimPrefix(ref, prefix), "@")
	if !ok || !regexp.MustCompile(`^[A-Za-z0-9_.-]+$`).MatchString(tag) || !IsDigest(digest) {
		return "", errors.New("MeTube requires an immutable selected image")
	}
	return t.Repository + "@" + digest, nil
}

func parseMeTubeModel(reader io.Reader, root string) (string, error) {
	var doc struct {
		Name     string
		Networks map[string]struct{ Name string }
		Services struct {
			MeTube map[string]any `json:"metube"`
		}
	}
	dec := json.NewDecoder(io.LimitReader(reader, 2<<20))
	if dec.Decode(&doc) != nil || dec.Decode(new(any)) != io.EOF || doc.Name != "vps" || doc.Networks["default"].Name != "vps_default" {
		return "", errors.New("MeTube Compose project not verified")
	}
	actual := doc.Services.MeTube
	ref, ok := actual["image"].(string)
	if !ok {
		return "", errors.New("MeTube image missing")
	}
	digest, err := metubeDigest(ref)
	if err != nil {
		return "", err
	}
	delete(actual, "image")
	var expected map[string]any
	if json.Unmarshal(reviewedMeTubeModel, &expected) != nil {
		return "", errors.New("invalid embedded MeTube model")
	}
	for _, v := range expected["volumes"].([]any) {
		mount := v.(map[string]any)
		src := mount["source"].(string)
		if strings.HasPrefix(src, "{ROOT}/") {
			mount["source"] = filepath.Join(root, strings.TrimPrefix(src, "{ROOT}/"))
		}
	}
	if !reflect.DeepEqual(actual, expected) {
		return "", errors.New("MeTube selected model differs from reviewed private storage/auth/resource contract")
	}
	return digest, nil
}

func verifyMeTubeDirectory(path string, disk func(string) (uint64, uint64, error), uid, gid uint32) (uint64, uint64, error) {
	resolved, err := filepath.EvalSymlinks(path)
	if err != nil || resolved != path || path == "/" {
		return 0, 0, errors.New("require an exact private tenant directory")
	}
	st, err := os.Lstat(path)
	if err != nil || !st.IsDir() || st.Mode() != os.ModeDir|0700 {
		return 0, 0, errors.New("private tenant directory must be mode 0700")
	}
	stat, ok := st.Sys().(*syscall.Stat_t)
	if !ok || stat.Uid != uid || stat.Gid != gid {
		return 0, 0, errors.New("tenant directory ownership not verified")
	}
	total, free, err := disk(path)
	if err != nil || total == 0 || free > total {
		return 0, 0, errors.New("tenant disk capacity not verified")
	}
	floor := max(uint64(20)<<30, total/5)
	if free <= floor {
		return free, floor, errors.New("MeTube tenant disk headroom breached")
	}
	return free, floor, nil
}

func readIssuerPin(path string) ([]byte, error) {
	resolved, err := filepath.EvalSymlinks(path)
	if err != nil || resolved != path {
		return nil, errors.New("issuer pin path not canonical")
	}
	st, err := os.Lstat(path)
	if err != nil || !st.Mode().IsRegular() || st.Size() <= 0 || st.Size() > 16<<10 {
		return nil, errors.New("issuer pin must be an exact regular public PEM file")
	}
	f, err := os.Open(path)
	if err != nil {
		return nil, errors.New("issuer pin unreadable")
	}
	defer f.Close()
	opened, err := f.Stat()
	if err != nil || !os.SameFile(st, opened) {
		return nil, errors.New("issuer pin changed")
	}
	raw, err := io.ReadAll(io.LimitReader(f, 16<<10))
	if err != nil {
		return nil, errors.New("issuer pin read failed")
	}
	block, rest := pem.Decode(raw)
	if block == nil || block.Type != "PUBLIC KEY" || len(strings.TrimSpace(string(rest))) != 0 {
		return nil, errors.New("issuer pin must contain one public key only")
	}
	pub, err := x509.ParsePKIXPublicKey(block.Bytes)
	if err != nil {
		return nil, errors.New("issuer public key invalid")
	}
	der, err := x509.MarshalPKIXPublicKey(pub)
	if err != nil {
		return nil, errors.New("issuer public key invalid")
	}
	return der, nil
}

func verifyMeTubePins(root string) error {
	base := filepath.Join(root, "configs/home/metube")
	ordinary, err := readIssuerPin(filepath.Join(base, "sso-ordinary-public.pem"))
	if err != nil {
		return err
	}
	scoped, err := readIssuerPin(filepath.Join(base, "sso-scoped-public.pem"))
	if err != nil {
		return err
	}
	if reflect.DeepEqual(ordinary, scoped) {
		return errors.New("issuer public keys are not distinct")
	}
	return nil
}

type MeTubePreflightEvidence struct {
	CanonicalModel     bool     `json:"canonical_model"`
	TenantDirectory    bool     `json:"private_tenant_directory"`
	DistinctIssuerPins bool     `json:"distinct_issuer_public_pins"`
	FreeBytes          uint64   `json:"tenant_free_bytes"`
	FloorBytes         uint64   `json:"tenant_floor_bytes"`
	CurrentImage       string   `json:"current_immutable_image,omitempty"`
	CurrentImageSource string   `json:"current_source_revision,omitempty"`
	RuntimeMounts      bool     `json:"runtime_mounts"`
	NativeSignIn       bool     `json:"native_sign_in"`
	PublicSignIn       bool     `json:"public_sign_in"`
	ApplySupported     bool     `json:"apply_supported"`
	RemainingGates     []string `json:"remaining_gates"`
}

// MeTubePreflight is read-only. It never opens tenant files or queues, resolves a
// credential, starts a worker, or reloads ingress. Public-key shape/distinctness
// is not proof of issuer provenance or authenticated tenant acceptance.
func (e Engine) MeTubePreflight(ctx context.Context, source string, probe func(context.Context, string) error) (out MeTubePreflightEvidence, err error) {
	out.RemainingGates = []string{"reviewed source provenance for prior/candidate image", "independently trusted issuer pins", "idle active jobs and closed ingress", "isolated synthetic tenant acceptance", "authenticated public smoke and exact rollback"}
	t, _ := FindTarget("home", "metube")
	if err = e.checkHost(t.Host); err != nil {
		return
	}
	if err = e.proveCanonical(ctx); err != nil {
		return
	}
	rev, err := e.sourceRevision(ctx)
	if err != nil || !validRevision(source) || rev != source {
		return out, errors.New("reviewed canonical source revision required")
	}
	if _, err = e.dockerStorage(ctx, t.Host); err != nil {
		return
	}
	raw, err := e.Runner.Run(ctx, false, "docker", "compose", "-p", "vps", "--project-directory", e.Root, "-f", "compose/home.yml", "config", "--no-interpolate", "--no-env-resolution", "--format", "json", "metube")
	if err != nil {
		return
	}
	out.CurrentImage, err = parseMeTubeModel(strings.NewReader(string(raw)), e.Root)
	if err != nil {
		return
	}
	out.CanonicalModel = true
	out.FreeBytes, out.FloorBytes, err = verifyMeTubeDirectory(metubeTenantRoot, e.Disk, 1000, 1000)
	if err != nil {
		return
	}
	out.TenantDirectory = true
	if err = verifyMeTubePins(e.Root); err != nil {
		return
	}
	out.DistinctIssuerPins = true
	containers, err := e.Status(ctx, "home", "metube")
	if err != nil {
		return
	}
	current := containers[0]
	ref, err := metubeDigest(current.ImageRef)
	if err != nil || ref != out.CurrentImage || !healthy(current) || current.Health != "healthy" {
		return out, errors.New("running MeTube identity or health not verified")
	}
	meta, err := e.image(ctx, out.CurrentImage)
	if err != nil || meta.ID != current.Image {
		return out, errors.New("running MeTube immutable image/config identity not verified")
	}
	if err = e.verifyMeTubeRuntime(ctx, current); err != nil {
		return
	}
	out.RuntimeMounts = true
	if validRevision(meta.SourceRevision) {
		out.CurrentImageSource = meta.SourceRevision
	}
	if err = probe(ctx, metubeNative); err != nil {
		return
	}
	out.NativeSignIn = true
	if err = probe(ctx, metubePublic); err != nil {
		return
	}
	out.PublicSignIn = true
	return out, nil
}

// A fixed projection checks only the selected container's mount boundaries and
// published listener. Do not inspect its environment or tenant content.
func (e Engine) verifyMeTubeRuntime(ctx context.Context, c Container) error {
	if !validConfigHash(c.ID) {
		return errors.New("invalid current MeTube container identity")
	}
	raw, err := e.Runner.Run(ctx, false, "docker", "inspect", "--format", `[{{json .Config.User}},{{json .Mounts}},{{json (index .NetworkSettings.Ports "8081/tcp")}},{{json .HostConfig.Privileged}}]`, c.ID)
	if err != nil {
		return err
	}
	return parseMeTubeRuntime(raw, e.Root)
}
func parseMeTubeRuntime(raw []byte, root string) error {
	var fields []json.RawMessage
	var user string
	var privileged bool
	var mounts []struct {
		Type, Source, Destination string
		RW                        bool
	}
	var ports []struct{ HostIP, HostPort string }
	if json.Unmarshal(raw, &fields) != nil || len(fields) != 4 ||
		json.Unmarshal(fields[0], &user) != nil || user != "1000:1000" ||
		json.Unmarshal(fields[1], &mounts) != nil || len(mounts) != 3 ||
		json.Unmarshal(fields[2], &ports) != nil || len(ports) != 1 || ports[0].HostIP != "100.69.166.78" || ports[0].HostPort != "22081" ||
		json.Unmarshal(fields[3], &privileged) != nil || privileged {
		return errors.New("running MeTube user/mount/listener boundary not verified")
	}
	expected := map[string]string{"/tenant": metubeTenantRoot, "/run/metube/ordinary.pem": filepath.Join(root, "configs/home/metube/sso-ordinary-public.pem"), "/run/metube/scoped.pem": filepath.Join(root, "configs/home/metube/sso-scoped-public.pem")}
	for _, m := range mounts {
		source, ok := expected[m.Destination]
		if !ok || m.Type != "bind" || m.Source != source || m.RW != (m.Destination == "/tenant") {
			return errors.New("running MeTube mount boundary differs")
		}
		delete(expected, m.Destination)
	}
	return nil
}
