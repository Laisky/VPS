package ops

import (
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/x509"
	"encoding/json"
	"encoding/pem"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"testing"
)

func TestMeTubeCanonicalModel(t *testing.T) {
	root, err := filepath.Abs("../../../../")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := exec.LookPath("docker"); err != nil {
		t.Skip("Docker Compose unavailable")
	}
	cmd := exec.Command("docker", "compose", "-p", "vps", "--project-directory", root, "-f", filepath.Join(root, "compose/home.yml"), "config", "--no-interpolate", "--no-env-resolution", "--format", "json", "metube")
	raw, err := cmd.Output()
	if err != nil {
		t.Fatal(err)
	}
	if _, err = parseMeTubeModel(bytes.NewReader(raw), root); err != nil {
		t.Fatal(err)
	}
}
func TestMeTubeModelRejectsChangedBoundary(t *testing.T) {
	root := t.TempDir()
	for _, key := range []string{"privileged", "environment", "volumes", "ports", "user", "security_opt", "tmpfs", "cap_drop", "mem_limit", "healthcheck"} {
		t.Run(key, func(t *testing.T) {
			var selected map[string]any
			if err := json.Unmarshal(reviewedMeTubeModel, &selected); err != nil {
				t.Fatal(err)
			}
			for _, v := range selected["volumes"].([]any) {
				m := v.(map[string]any)
				m["source"] = strings.ReplaceAll(m["source"].(string), "{ROOT}", root)
			}
			selected["image"] = "ghcr.io/laisky/metube:version@" + oldImage
			doc := map[string]any{"name": "vps", "networks": map[string]any{"default": map[string]any{"name": "vps_default"}}, "services": map[string]any{"metube": selected}}
			encoded, _ := json.Marshal(doc)
			if _, err := parseMeTubeModel(bytes.NewReader(encoded), root); err != nil {
				t.Fatal(err)
			}
			selected[key] = true
			encoded, _ = json.Marshal(doc)
			if _, err := parseMeTubeModel(bytes.NewReader(encoded), root); err == nil {
				t.Fatal("boundary divergence accepted")
			}
		})
	}
	for _, ref := range []string{"ghcr.io/laisky/metube:latest", "ghcr.io/other/metube@" + oldImage, "ghcr.io/laisky/metube:bad tag@" + oldImage} {
		if _, err := metubeDigest(ref); err == nil {
			t.Fatal("unsafe ref accepted")
		}
	}
}
func TestMeTubeDirectoryAndPins(t *testing.T) {
	root := t.TempDir()
	if err := os.Chmod(root, 0700); err != nil {
		t.Fatal(err)
	}
	st, _ := os.Stat(root)
	owner := st.Sys().(*syscall.Stat_t)
	enough := func(string) (uint64, uint64, error) { return 100 << 30, 21 << 30, nil }
	low := func(string) (uint64, uint64, error) { return 200 << 30, 39 << 30, nil }
	if _, _, err := verifyMeTubeDirectory(root, enough, owner.Uid, owner.Gid); err != nil {
		t.Fatal(err)
	}
	if _, _, err := verifyMeTubeDirectory(root, low, owner.Uid, owner.Gid); err == nil {
		t.Fatal("low disk accepted")
	}
	if _, _, err := verifyMeTubeDirectory(root, enough, owner.Uid+1, owner.Gid); err == nil {
		t.Fatal("wrong owner accepted")
	}
	if err := os.Chmod(root, 0755); err != nil {
		t.Fatal(err)
	}
	if _, _, err := verifyMeTubeDirectory(root, enough, owner.Uid, owner.Gid); err == nil {
		t.Fatal("open directory accepted")
	}
	if err := os.Chmod(root, 0700); err != nil {
		t.Fatal(err)
	}
	base := filepath.Join(root, "configs/home/metube")
	if err := os.MkdirAll(base, 0700); err != nil {
		t.Fatal(err)
	}
	write := func(name string) []byte {
		pub, _, err := ed25519.GenerateKey(rand.Reader)
		if err != nil {
			t.Fatal(err)
		}
		der, err := x509.MarshalPKIXPublicKey(pub)
		if err != nil {
			t.Fatal(err)
		}
		raw := pem.EncodeToMemory(&pem.Block{Type: "PUBLIC KEY", Bytes: der})
		if err = os.WriteFile(filepath.Join(base, name), raw, 0600); err != nil {
			t.Fatal(err)
		}
		return raw
	}
	ordinary := write("sso-ordinary-public.pem")
	write("sso-scoped-public.pem")
	if err := verifyMeTubePins(root); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(base, "sso-scoped-public.pem"), ordinary, 0600); err != nil {
		t.Fatal(err)
	}
	if err := verifyMeTubePins(root); err == nil {
		t.Fatal("duplicate pin accepted")
	}
}
func TestMeTubeRuntimeMountFence(t *testing.T) {
	root := t.TempDir()
	raw := func(rw bool) []byte {
		b, _ := json.Marshal([]any{"1000:1000", []map[string]any{
			{"Type": "bind", "Source": metubeTenantRoot, "Destination": "/tenant", "RW": true},
			{"Type": "bind", "Source": filepath.Join(root, "configs/home/metube/sso-ordinary-public.pem"), "Destination": "/run/metube/ordinary.pem", "RW": rw},
			{"Type": "bind", "Source": filepath.Join(root, "configs/home/metube/sso-scoped-public.pem"), "Destination": "/run/metube/scoped.pem", "RW": false},
		}, []map[string]string{{"HostIP": "100.69.166.78", "HostPort": "22081"}}, false})
		return b
	}
	if err := parseMeTubeRuntime(raw(false), root); err != nil {
		t.Fatal(err)
	}
	if err := parseMeTubeRuntime(raw(true), root); err == nil {
		t.Fatal("writable issuer pin accepted")
	}
}
func TestMeTubePreflightCannotActivate(t *testing.T) {
	target, _ := FindTarget("home", "metube")
	p, err := Plan(target, target.Repository+"@"+oldImage, newImage, 1)
	if err != nil || p.ApplySupported {
		t.Fatal("tenant operation must remain gated")
	}
}
