package ops

import (
	"bytes"
	"encoding/json"
	"os/exec"
	"path/filepath"
	"testing"
)

func TestPythonRamjetCanonicalModel(t *testing.T) {
	root, err := filepath.Abs("../../../../")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := exec.LookPath("docker"); err != nil {
		t.Skip("Docker Compose unavailable")
	}
	cmd := exec.Command("docker", "compose", "-p", "vps", "--project-directory", root, "-f", filepath.Join(root, "compose/home.yml"), "config", "--no-interpolate", "--no-env-resolution", "--format", "json", "ramjet")
	raw, err := cmd.Output()
	if err != nil {
		t.Fatal(err)
	}
	if err = parsePythonRamjetModel(raw, root); err != nil {
		t.Fatal(err)
	}
}
func TestPythonRamjetModelAndRuntimeFence(t *testing.T) {
	root := t.TempDir()
	var model map[string]any
	if err := json.Unmarshal(pythonRamjetModel, &model); err != nil {
		t.Fatal(err)
	}
	model["env_file"].([]any)[0].(map[string]any)["path"] = filepath.Join(root, "configs/home/ramjet-python/runtime.env")
	doc := map[string]any{"name": "vps", "networks": map[string]any{"default": map[string]any{"name": "vps_default"}}, "services": map[string]any{"ramjet": model}}
	raw, _ := json.Marshal(doc)
	if err := parsePythonRamjetModel(raw, root); err != nil {
		t.Fatal(err)
	}
	model["privileged"] = true
	raw, _ = json.Marshal(doc)
	if err := parsePythonRamjetModel(raw, root); err == nil {
		t.Fatal("unreviewed privilege accepted")
	}
	runtime := []byte(`[["python","-m","ramjet","-t","gptchat","--debug"],"always","vps_default","json-file",{"max-size":"30m"},[{"Type":"bind","Source":"/home/laisky/data/langchain/index-azure","Destination":"/var/lib/openai/index","RW":true}],[{"HostIP":"100.69.166.78","HostPort":"22280"}]]`)
	if err := parsePythonRamjetRuntime(runtime); err != nil {
		t.Fatal(err)
	}
	if err := parsePythonRamjetRuntime(bytes.ReplaceAll(runtime, []byte("index-azure"), []byte("other"))); err == nil {
		t.Fatal("wrong index accepted")
	}
	if _, err := pythonRamjetDigest("ppcelery/ramjet:latest"); err == nil {
		t.Fatal("mutable active image accepted")
	}
	t0, _ := FindTarget("home", "ramjet")
	plan, err := Plan(t0, t0.Repository+"@"+oldImage, newImage, 1)
	if err != nil || plan.ApplySupported {
		t.Fatal("Python worker must remain gated")
	}
}
