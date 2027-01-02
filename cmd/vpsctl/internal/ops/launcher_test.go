package ops

import (
	"context"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// Qualify compatibility with the existing shell launcher without touching
// /run/lock, user home state, Docker, op or any production credential.
func TestLauncherSharesHostLockAndRecoveryGuard(t *testing.T) {
	if os.Getenv("VPSCTL_COMPOSE_TEST") != "1" {
		t.Skip("set VPSCTL_COMPOSE_TEST=1 for launcher integration")
	}
	raw, err := os.ReadFile("../../../../scripts/vps-compose")
	if err != nil {
		t.Fatal(err)
	}
	root := t.TempDir()
	home := filepath.Join(root, "home")
	bin := filepath.Join(home, ".local/bin")
	lockDir := filepath.Join(root, "locks")
	for _, d := range []string{bin, lockDir, filepath.Join(root, "scripts"), filepath.Join(root, "configs/b1"), filepath.Join(home, ".local/state/vpsctl/b1")} {
		if err := os.MkdirAll(d, 0700); err != nil {
			t.Fatal(err)
		}
	}
	wrapper := filepath.Join(root, "scripts/vps-compose")
	files := map[string]string{
		wrapper: strings.ReplaceAll(string(raw), "/run/lock", lockDir),
		filepath.Join(root, "configs/b1/env-files.txt"): "configs/b1/test.env\n",
		filepath.Join(root, "configs/b1/test.env"):      "SYNTHETIC=fixture\n",
		filepath.Join(bin, "getent"):                    "#!/bin/sh\nprintf 'fixture:x:1:1:fixture:%s:/bin/sh\\n' \"$HOME\"\n",
		filepath.Join(bin, "op"):                        "#!/bin/sh\ncase \"$*\" in *' /bin/true') : > \"$HOME/ready\"; sleep 1;; esac\nexit 0\n",
	}
	for p, b := range files {
		if err := os.WriteFile(p, []byte(b), 0700); err != nil {
			t.Fatal(err)
		}
	}
	run := func(ctx context.Context, args ...string) *exec.Cmd {
		cmd := exec.CommandContext(ctx, wrapper, args...)
		cmd.Env = append(os.Environ(), "HOME="+home, "PATH="+bin+":"+os.Getenv("PATH"))
		return cmd
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	first := run(ctx, "b1", "exec-with-env", "/bin/true")
	if err := first.Start(); err != nil {
		t.Fatal(err)
	}
	defer func() {
		if first.ProcessState == nil {
			_ = first.Process.Kill()
			_ = first.Wait()
		}
	}()
	deadline := time.Now().Add(3 * time.Second)
	for {
		if _, err := os.Stat(filepath.Join(home, "ready")); err == nil {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("launcher did not reach fake child")
		}
		time.Sleep(5 * time.Millisecond)
	}
	lockFile := filepath.Join(lockDir, "laisky-vps-b1.lock")
	if release, err := lockPath(lockFile); err == nil {
		release()
		t.Fatal("typed lock does not exclude launcher")
	}
	if err := run(ctx, "b1", "up", "-d", "wiki").Run(); err == nil {
		t.Fatal("concurrent launcher mutation accepted")
	}
	if err := run(ctx, "b1", "config", "--quiet").Run(); err != nil {
		t.Fatal("read-only config should remain available")
	}
	if err := first.Wait(); err != nil {
		t.Fatal(err)
	}
	unlock, err := lockPath(lockFile)
	if err != nil {
		t.Fatal(err)
	}
	unlock()
	if err := os.WriteFile(filepath.Join(home, ".local/state/vpsctl/b1/recovery.json"), []byte("{}"), 0600); err != nil {
		t.Fatal(err)
	}
	err = run(ctx, "b1", "exec-with-env", "/bin/true").Run()
	var exit *exec.ExitError
	if !errors.As(err, &exit) || exit.ExitCode() == 0 {
		t.Fatal("recovery guard must reject launcher mutations")
	}
	if err := run(ctx, "b1", "config", "--quiet").Run(); err != nil {
		t.Fatal("read-only config must remain available during recovery")
	}
}
