package ops

import (
	"bytes"
	"os/exec"
	"path/filepath"
	"testing"
)

func TestDataPreflightCanonicalLayouts(t *testing.T) {
	root, err := filepath.Abs("../../../../")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := exec.LookPath("docker"); err != nil {
		t.Skip("Docker Compose unavailable")
	}
	for _, v := range [][2]string{{"b1", "postgre"}, {"dev", "postgre"}, {"home", "minio"}, {"fs", "minio"}} {
		t.Run(v[0]+"/"+v[1], func(t *testing.T) {
			target, err := FindTarget(v[0], v[1])
			if err != nil {
				t.Fatal(err)
			}
			layout, ok := dataProfile(target)
			if !ok {
				t.Fatal("profile missing")
			}
			cmd := exec.Command("docker", "compose", "-p", "vps", "--project-directory", root, "-f", filepath.Join(root, "compose", v[0]+".yml"), "config", "--no-interpolate", "--no-env-resolution", "--format", "json", v[1])
			raw, err := cmd.Output()
			if err != nil {
				t.Fatal(err)
			}
			if err = dataModel(raw, target, layout); err != nil {
				t.Fatal(err)
			}
			changed := bytes.ReplaceAll(raw, []byte(layout.address), []byte("0.0.0.0"))
			if err = dataModel(changed, target, layout); err == nil {
				t.Fatal("changed data listener accepted")
			}
		})
	}
}
func TestDataRuntimeGuard(t *testing.T) {
	t0, _ := FindTarget("b1", "postgre")
	layout, _ := dataProfile(t0)
	raw := []byte(`["vps_default","unless-stopped",false,[{"Type":"bind","Source":"/var/lib/postgresql/data","Destination":"/var/lib/postgresql/data","RW":true}],{"5432/tcp":[{"HostIP":"100.122.41.16","HostPort":"5432"}]}]`)
	if err := dataRuntime(raw, layout); err != nil {
		t.Fatal(err)
	}
	if err := dataRuntime(bytes.ReplaceAll(raw, []byte("100.122.41.16"), []byte("0.0.0.0")), layout); err == nil {
		t.Fatal("public port accepted")
	}
	if err := dataRuntime(bytes.ReplaceAll(raw, []byte("/var/lib/postgresql/data"), []byte("/tmp/data")), layout); err == nil {
		t.Fatal("wrong data mount accepted")
	}
	p, err := Plan(t0, t0.Repository+"@"+oldImage, newImage, 1)
	if err != nil || p.ApplySupported {
		t.Fatal("database mutation must remain gated")
	}
}
