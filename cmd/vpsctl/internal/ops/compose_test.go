package ops

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"testing"
)

// This exercise invokes real Compose config on a fresh synthetic fixture. It
// never starts, pulls, tags, or inspects a live workload, or resolves a vault.
func TestActualStaticComposeModel(t *testing.T) {
	if os.Getenv("VPSCTL_COMPOSE_TEST") != "1" {
		t.Skip("set VPSCTL_COMPOSE_TEST=1 for real Compose model verification")
	}
	for _, service := range []string{"channel_boardcast", "wiki"} {
		t.Run(service, func(t *testing.T) {
			target, err := FindTarget("b1", service)
			if err != nil {
				t.Fatal(err)
			}
			profile, _ := staticProfile(target)
			root := t.TempDir()
			if err := os.MkdirAll(filepath.Join(root, "compose"), 0700); err != nil {
				t.Fatal(err)
			}
			image := target.Repository + "@" + newImage
			extra := ""
			if profile.envFile != "" {
				path := filepath.Join(root, profile.envFile)
				if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
					t.Fatal(err)
				}
				if err := os.WriteFile(path, []byte("PUBLIC_NAME=fixture\n"), 0600); err != nil {
					t.Fatal(err)
				}
				extra = fmt.Sprintf("    env_file: [./%s]\n", profile.envFile)
			}
			if profile.dns {
				extra += "    dns: [1.1.1.1, 8.8.8.8]\n"
			}
			render := func(ref, additional string) {
				model := fmt.Sprintf("services:\n  %s:\n    image: %s\n    restart: %s\n    ports: [\"100.122.41.16:%s:%d\"]\n    logging:\n      driver: json-file\n      options: {max-size: 50m}\n    sysctls: {net.mptcp.enabled: \"0\"}\n%s%s", service, ref, profile.restart, profile.published, profile.containerPort, extra, additional)
				if err := os.WriteFile(filepath.Join(root, "compose/b1.yml"), []byte(model), 0600); err != nil {
					t.Fatal(err)
				}
			}
			e := NewEngine(root)
			render(image, "")
			if got, err := e.staticModel(context.Background(), target); err != nil || got != image {
				t.Fatalf("real Compose profile did not match: %s %v", got, err)
			}
			render(target.Repository+":latest", "")
			if _, err := e.staticModel(context.Background(), target); err == nil {
				t.Fatal("mutable canonical ref accepted")
			}
			render(image, "    volumes: [\"./test-data:/data\"]\n")
			if _, err := e.staticModel(context.Background(), target); err == nil {
				t.Fatal("unqualified mount accepted")
			}
		})
	}
}
