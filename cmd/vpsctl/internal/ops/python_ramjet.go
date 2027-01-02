package ops

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"strings"
)

const pythonRamjetHealth = "http://100.69.166.78:22280/health"
const pythonRamjetIndex = "/home/laisky/data/langchain/index-azure"

var pythonRamjetModel = []byte(`
{
 "command":"python -m ramjet -t gptchat --debug",
 "deploy":{"replicas":1},
 "env_file":[{"path":"{ROOT}/configs/home/ramjet-python/runtime.env","required":true}],
 "image":"ppcelery/ramjet:latest",
 "logging":{"driver":"json-file","options":{"max-size":"30m"}},
 "networks":{"default":null},
 "ports":[{"host_ip":"100.69.166.78","mode":"ingress","protocol":"tcp","published":"22280","target":37851}],
 "restart":"always",
 "volumes":[{"bind":{"create_host_path":true},"source":"/home/laisky/data/langchain/index-azure","target":"/var/lib/openai/index","type":"bind"}]
}`)

func parsePythonRamjetModel(raw []byte, root string) error {
	var doc struct {
		Name     string
		Networks map[string]struct{ Name string }
		Services struct{ Ramjet map[string]any }
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	if dec.Decode(&doc) != nil || dec.Decode(new(any)) != io.EOF || doc.Name != "vps" || doc.Networks["default"].Name != "vps_default" {
		return errors.New("Python Ramjet Compose project not verified")
	}
	var expected map[string]any
	if json.Unmarshal(pythonRamjetModel, &expected) != nil {
		return errors.New("invalid Python Ramjet reference model")
	}
	expected["env_file"].([]any)[0].(map[string]any)["path"] = filepath.Join(root, "configs/home/ramjet-python/runtime.env")
	if !reflect.DeepEqual(doc.Services.Ramjet, expected) {
		return errors.New("Python Ramjet model differs from reviewed worker contract")
	}
	return nil
}

func pythonRamjetDigest(ref string) (string, error) {
	t, _ := FindTarget("home", "ramjet")
	if ValidateImage(t, ref) == nil {
		return ref, nil
	}
	prefix := t.Repository + ":"
	if !strings.HasPrefix(ref, prefix) {
		return "", errors.New("unqualified Python Ramjet image")
	}
	tag, digest, ok := strings.Cut(strings.TrimPrefix(ref, prefix), "@")
	if !ok || !regexp.MustCompile(`^[A-Za-z0-9_.-]+$`).MatchString(tag) || !IsDigest(digest) {
		return "", errors.New("Python Ramjet requires exact immutable running image")
	}
	return t.Repository + "@" + digest, nil
}

func parsePythonRamjetRuntime(raw []byte) error {
	var fields []json.RawMessage
	var cmd []string
	var restart, network, logDriver string
	var opts map[string]string
	var mounts []struct {
		Type, Source, Destination string
		RW                        bool
	}
	var ports []struct{ HostIP, HostPort string }
	if json.Unmarshal(raw, &fields) != nil || len(fields) != 7 ||
		json.Unmarshal(fields[0], &cmd) != nil || !reflect.DeepEqual(cmd, []string{"python", "-m", "ramjet", "-t", "gptchat", "--debug"}) ||
		json.Unmarshal(fields[1], &restart) != nil || restart != "always" ||
		json.Unmarshal(fields[2], &network) != nil || network != "vps_default" ||
		json.Unmarshal(fields[3], &logDriver) != nil || logDriver != "json-file" ||
		json.Unmarshal(fields[4], &opts) != nil || !reflect.DeepEqual(opts, map[string]string{"max-size": "30m"}) ||
		json.Unmarshal(fields[5], &mounts) != nil || len(mounts) != 1 || mounts[0].Type != "bind" || mounts[0].Source != pythonRamjetIndex || mounts[0].Destination != "/var/lib/openai/index" || !mounts[0].RW ||
		json.Unmarshal(fields[6], &ports) != nil || len(ports) != 1 || ports[0].HostIP != "100.69.166.78" || ports[0].HostPort != "22280" {
		return errors.New("Python Ramjet worker runtime differs from reviewed boundary")
	}
	return nil
}

type PythonRamjetEvidence struct {
	CanonicalModel  bool     `json:"canonical_model"`
	RuntimeBoundary bool     `json:"runtime_boundary"`
	IndexDirectory  bool     `json:"existing_index_directory"`
	Image           string   `json:"current_immutable_image,omitempty"`
	ImageSource     string   `json:"current_source_revision,omitempty"`
	NativeHealth    bool     `json:"native_health"`
	PublishedHealth bool     `json:"published_health"`
	ApplySupported  bool     `json:"apply_supported"`
	RemainingGates  []string `json:"remaining_gates"`
}

// No index data, settings, vault or credential values are read. The existing
// source health script probes only native loopback response.
func (e Engine) PythonRamjetPreflight(ctx context.Context, source string, probe func(context.Context, string) error) (out PythonRamjetEvidence, err error) {
	out.RemainingGates = []string{"reviewed prior/candidate source identity", "same-resolved settings in protected release child", "index/task compatibility and idle work", "domain-specific task acceptance and exact rollback"}
	t, _ := FindTarget("home", "ramjet")
	raw, err := e.readOnlySelectedModel(ctx, t, source)
	if err != nil {
		return
	}
	if err = parsePythonRamjetModel(raw, e.Root); err != nil {
		return
	}
	out.CanonicalModel = true
	resolved, err := filepath.EvalSymlinks(pythonRamjetIndex)
	st, stErr := os.Lstat(pythonRamjetIndex)
	if err != nil || stErr != nil || resolved != pythonRamjetIndex || !st.IsDir() {
		return out, errors.New("exact existing index directory not verified")
	}
	out.IndexDirectory = true
	list, err := e.Status(ctx, t.Host, t.Service)
	if err != nil {
		return
	}
	c := list[0]
	if !healthy(c) || !validConfigHash(c.ID) {
		return out, errors.New("current Python Ramjet runtime not ready")
	}
	out.Image, err = pythonRamjetDigest(c.ImageRef)
	if err != nil {
		return
	}
	meta, err := e.image(ctx, out.Image)
	if err != nil || meta.ID != c.Image {
		return out, errors.New("Python Ramjet immutable current image not verified")
	}
	if validRevision(meta.SourceRevision) {
		out.ImageSource = meta.SourceRevision
	}
	raw, err = e.Runner.Run(ctx, false, "docker", "inspect", "--format", `[{{json .Config.Cmd}},{{json .HostConfig.RestartPolicy.Name}},{{json .HostConfig.NetworkMode}},{{json .HostConfig.LogConfig.Type}},{{json .HostConfig.LogConfig.Config}},{{json .Mounts}},{{json (index .NetworkSettings.Ports "37851/tcp")}}]`, c.ID)
	if err != nil {
		return
	}
	if err = parsePythonRamjetRuntime(raw); err != nil {
		return
	}
	out.RuntimeBoundary = true
	if _, err = e.Runner.Run(ctx, true, "docker", "exec", c.ID, "python", "/app/scripts/check_container_health.py"); err != nil {
		return
	}
	out.NativeHealth = true
	if err = probe(ctx, pythonRamjetHealth); err != nil {
		return
	}
	out.PublishedHealth = true
	return out, nil
}
