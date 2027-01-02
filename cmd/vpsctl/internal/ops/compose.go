package ops

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
)

func writeOverlay(t Target, ref string) (string, func(), error) {
	dir, err := os.MkdirTemp("", "vpsctl-image-")
	if err != nil {
		return "", nil, err
	}
	path := filepath.Join(dir, "image.json")
	clean := func() { _ = os.Remove(path); _ = os.Remove(dir) }
	raw, err := json.Marshal(map[string]any{"services": map[string]any{t.Service: map[string]string{"image": ref}}})
	if err != nil {
		clean()
		return "", nil, err
	}
	if err = os.WriteFile(path, raw, 0600); err != nil {
		clean()
		return "", nil, err
	}
	return path, clean, nil
}

// broadcastModel proves the canonical selected service is the documented
// upstream public stateless site. No rendered secret environment is requested.
func (e Engine) staticModel(ctx context.Context, t Target) (string, error) {
	profile, ok := staticProfile(t)
	if !ok {
		return "", errors.New("profile not qualified")
	}
	raw, err := e.Runner.Run(ctx, false, "docker", "compose", "-p", "vps", "--project-directory", e.Root, "-f", "compose/b1.yml", "config", "--no-interpolate", "--no-env-resolution", "--format", "json", t.Service)
	if err != nil {
		return "", err
	}
	var m struct {
		Name     string
		Services map[string]map[string]json.RawMessage
		Networks map[string]struct{ Name string }
	}
	if json.Unmarshal(raw, &m) != nil || m.Name != "vps" || len(m.Services) != 1 || m.Networks["default"].Name != "vps_default" {
		return "", errors.New("selected compose project not verified")
	}
	model := m.Services[t.Service]
	allowed := map[string]bool{"image": true, "logging": true, "networks": true, "ports": true, "restart": true, "sysctls": true}
	if profile.envFile != "" {
		allowed["env_file"] = true
	}
	if profile.dns {
		allowed["dns"] = true
	}
	for key := range model {
		if !allowed[key] {
			return "", errors.New("stateless canonical model contains an unqualified setting")
		}
	}
	var image, restart string
	var ports []struct {
		HostIP    string `json:"host_ip"`
		Published string
		Target    int
		Protocol  string
		Mode      string
	}
	var envFiles []struct {
		Path     string
		Required bool
	}
	var dns []string
	var networks map[string]json.RawMessage
	var sysctls map[string]string
	var logging struct {
		Driver  string
		Options map[string]string
	}
	if json.Unmarshal(model["image"], &image) != nil || ValidateImage(t, image) != nil ||
		json.Unmarshal(model["restart"], &restart) != nil || restart != profile.restart ||
		json.Unmarshal(model["ports"], &ports) != nil || len(ports) != 1 ||
		ports[0].HostIP != "100.122.41.16" || ports[0].Published != profile.published || ports[0].Target != profile.containerPort || ports[0].Protocol != "tcp" || ports[0].Mode != "ingress" ||
		json.Unmarshal(model["networks"], &networks) != nil || len(networks) != 1 || string(networks["default"]) != "null" ||
		json.Unmarshal(model["sysctls"], &sysctls) != nil || len(sysctls) != 1 || sysctls["net.mptcp.enabled"] != "0" ||
		json.Unmarshal(model["logging"], &logging) != nil || logging.Driver != "json-file" || len(logging.Options) != 1 || logging.Options["max-size"] != "50m" {
		return "", errors.New("canonical immutable pin or stateless model not verified")
	}
	if profile.envFile != "" {
		if json.Unmarshal(model["env_file"], &envFiles) != nil || len(envFiles) != 1 || !envFiles[0].Required ||
			envFiles[0].Path != filepath.Join(e.Root, profile.envFile) {
			return "", errors.New("checked-in public runtime envfile not verified")
		}
		st, err := os.Lstat(envFiles[0].Path)
		if err != nil || !st.Mode().IsRegular() {
			return "", errors.New("checked-in public runtime envfile not verified")
		}
	}
	if profile.dns && (json.Unmarshal(model["dns"], &dns) != nil || len(dns) != 2 || dns[0] != "1.1.1.1" || dns[1] != "8.8.8.8") {
		return "", errors.New("stateless DNS settings not verified")
	}
	return image, nil
}
func (e Engine) modelHash(ctx context.Context, t Target, overlay string) (string, error) {
	var overlays []string
	if overlay != "" {
		overlays = []string{overlay}
	}
	raw, err := e.vaultCompose(ctx, false, t.Host, overlays, "config", "--hash", t.Service)
	if err != nil {
		return "", err
	}
	parts := strings.Fields(string(raw))
	if len(parts) != 2 || parts[0] != t.Service || !validConfigHash(parts[1]) {
		return "", errors.New("selected compose config hash not verified")
	}
	return parts[1], nil
}
func (e Engine) checkPriorModel(ctx context.Context, t Target, ref, expectedHash string) error {
	return checkPriorModelWith(ctx, t, ref, expectedHash, func(ctx context.Context, overlay string) (string, error) { return e.modelHash(ctx, t, overlay) })
}
func checkPriorModelWith(ctx context.Context, t Target, ref, expectedHash string, hashFn func(context.Context, string) (string, error)) error {
	if !validOriginalRef(t, ref) || !validConfigHash(expectedHash) {
		return errors.New("actual prior image reference/config proof missing")
	}
	overlay, clean, err := writeOverlay(t, ref)
	if err != nil {
		return err
	}
	defer clean()
	hash, err := hashFn(ctx, overlay)
	if err != nil || hash != expectedHash {
		return errors.New("actual prior compose config differs from canonical image-only model")
	}
	return nil
}
func (e Engine) verifySource(ctx context.Context, t Target, expected string) error {
	if !validRevision(expected) {
		return errors.New("apply requires --expected-source exact reviewed VPS revision")
	}
	if err := e.checkHost(t.Host); err != nil {
		return err
	}
	if err := e.proveCanonical(ctx); err != nil {
		return err
	}
	revision, err := e.sourceRevision(ctx)
	if err != nil || revision != expected {
		return errors.New("canonical checkout does not match reviewed source revision")
	}
	marker, err := os.ReadFile(filepath.Join(e.Root, "scripts/vps-compose"))
	if err != nil || !strings.Contains(string(marker), "VPSCTL_HOST_LOCK_PROTOCOL_V1") {
		return errors.New("canonical launcher lacks shared lock and recovery protocol")
	}
	return nil
}
func (e Engine) activate(ctx context.Context, t Target, overlay string) error {
	var overlays []string
	if overlay != "" {
		overlays = []string{overlay}
	}
	_, err := e.vaultCompose(ctx, true, t.Host, overlays, "up", "-d", "--no-deps", "--no-build", "--pull", "never", "--force-recreate", t.Service)
	return err
}
