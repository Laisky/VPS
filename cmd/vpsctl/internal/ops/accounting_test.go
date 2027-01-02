package ops

import (
	"encoding/json"
	"os/exec"
	"path/filepath"
	"testing"
)

func TestAccountingCanonicalModel(t *testing.T) {
	root, err := filepath.Abs("../../../../")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := exec.LookPath("docker"); err != nil {
		t.Skip("Docker Compose unavailable")
	}
	cmd := exec.Command("docker", "compose", "-p", "vps", "--project-directory", root, "-f", filepath.Join(root, "compose/b1.yml"), "config", "--no-interpolate", "--no-env-resolution", "--format", "json", "accounting")
	raw, err := cmd.Output()
	if err != nil {
		t.Fatal(err)
	}
	if _, err := parseAccountingModel(raw); err != nil {
		t.Fatal(err)
	}
}
func TestAccountingModelFailsClosed(t *testing.T) {
	for _, field := range []string{"environment", "ports", "read_only", "cap_drop", "volumes", "privileged", "networks", "security_opt"} {
		t.Run(field, func(t *testing.T) {
			var model map[string]any
			if err := json.Unmarshal(reviewedAccountingModel, &model); err != nil {
				t.Fatal(err)
			}
			model["image"] = "ghcr.io/laisky/accounting@" + oldImage
			doc := map[string]any{"name": "vps", "networks": map[string]any{"default": map[string]any{"name": "vps_default"}}, "services": map[string]any{"accounting": model}}
			raw, _ := json.Marshal(doc)
			if _, err := parseAccountingModel(raw); err != nil {
				t.Fatal(err)
			}
			model[field] = "unreviewed"
			raw, _ = json.Marshal(doc)
			if _, err := parseAccountingModel(raw); err == nil {
				t.Fatal("unreviewed configuration accepted")
			}
		})
	}
}
func TestAccountingRuntimeAndSchemaGates(t *testing.T) {
	if err := parseAccountingRuntime([]byte(`[true,false,[{"HostIP":"127.0.0.1","HostPort":"18084"}],[],["ALL"]]`)); err != nil {
		t.Fatal(err)
	}
	for _, raw := range []string{
		`[false,false,[{"HostIP":"127.0.0.1","HostPort":"18084"}],[],["ALL"]]`,
		`[true,true,[{"HostIP":"127.0.0.1","HostPort":"18084"}],[],["ALL"]]`,
		`[true,false,[{"HostIP":"0.0.0.0","HostPort":"18084"}],[],["ALL"]]`,
		`[true,false,[{"HostIP":"127.0.0.1","HostPort":"18084"}],[{"Type":"bind"}],["ALL"]]`,
	} {
		if err := parseAccountingRuntime([]byte(raw)); err == nil {
			t.Fatal("unsafe runtime accepted")
		}
	}
	target, _ := FindTarget("b1", "accounting")
	plan, err := Plan(target, target.Repository+"@"+oldImage, newImage, 1)
	if err != nil || plan.ApplySupported {
		t.Fatal("schema-changing release must remain gated")
	}
}
