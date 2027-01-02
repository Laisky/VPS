package ops

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func workerFixtureModel(host, ref string) map[string]any {
	tasks := "heartbeat,gptchat,arweave,jav,telegram_notes,postgres,cv,pieverse_alert"
	logSize := "50m"
	if host == "home" {
		tasks = "heartbeat,ssl-monitor,rss,keyword,gptchat"
		logSize = "10m"
	}
	env := map[string]string{"CHROMEDP_SEMA_LIMIT": "2"}
	for _, key := range []string{"RAMJET__SERVER", "RAMJET__LOGGER", "RAMJET__EMAIL", "RAMJET__OPENAI", "RAMJET__REDIS", "RAMJET__DB", "RAMJET__TASKS", "RAMJET__WEB"} {
		env[key] = "${VPS_RESOLVED_RAMJET_GO_VALUE_" + key + ":?Resolve Go Ramjet vault manifest first}"
	}
	s := map[string]any{"image": ref, "command": []string{"-t", tasks, "--config=", "--debug"}, "init": true, "restart": "always", "logging": map[string]any{"driver": "json-file", "options": map[string]string{"max-size": logSize}}, "environment": env, "networks": map[string]any{"default": nil}}
	if host == "b1" {
		s["ports"] = []map[string]any{{"host_ip": "100.122.41.16", "published": "24456", "target": 24456, "protocol": "tcp", "mode": "ingress"}}
		s["volumes"] = []map[string]any{{"type": "bind", "source": graphqlTokenSource, "target": graphqlTokenTarget, "read_only": true, "bind": map[string]any{"create_host_path": false}}}
		for k, v := range map[string]string{"APP_LOG_OTLP_ENDPOINT": oneAPIHTTP, "APP_TRACE_OTLP_ENABLED": "true", "APP_LOG_OTLP_TOKEN_FILE": graphqlTokenTarget, "APP_LOG_OTLP_ALLOW_PRIVATE_HTTP": "true", "APP_LOG_OTLP_HOST": "b1", "APP_LOG_OTLP_ENV": "production"} {
			env[k] = v
		}
	}
	return map[string]any{"name": "vps", "networks": map[string]any{"default": map[string]string{"name": "vps_default"}}, "services": map[string]any{"go-ramjet": s}}
}
func TestRamjetModelPolicy(t *testing.T) {
	ref := "ppcelery/go-ramjet@" + newImage
	for _, host := range []string{"home", "b1"} {
		for _, failure := range []string{"", "wrong-image", "config", "raw-env", "extra-privilege", "wrong-network"} {
			target, _ := FindTarget(host, "go-ramjet")
			doc := workerFixtureModel(host, ref)
			s := doc["services"].(map[string]any)["go-ramjet"].(map[string]any)
			switch failure {
			case "wrong-image":
				s["image"] = "latest"
			case "config":
				s["command"] = []string{"--config=/tmp/file"}
			case "raw-env":
				s["environment"].(map[string]string)["RAMJET__DB"] = "synthetic-not-reference"
			case "extra-privilege":
				s["privileged"] = true
			case "wrong-network":
				s["networks"] = map[string]any{"other": nil}
			}
			b, _ := json.Marshal(doc)
			_, err := parseWorkerModel(strings.NewReader(string(b)), target, ref)
			if (failure == "") != (err == nil) {
				t.Fatalf("%s %s worker model %v", host, failure, err)
			}
		}
	}
}
func TestActualWorkerModelAndOfflineIsolation(t *testing.T) {
	if os.Getenv("VPSCTL_COMPOSE_TEST") != "1" {
		t.Skip("set VPSCTL_COMPOSE_TEST=1 for real Compose fixture")
	}
	root, err := filepath.Abs("../../../../")
	if err != nil {
		t.Fatal(err)
	}
	for _, host := range []string{"b1", "home"} {
		t.Run(host, func(t *testing.T) {
			target, _ := FindTarget(host, "go-ramjet")
			ref := target.Repository + "@" + newImage
			overlay, clean, err := writeOverlay(target, ref)
			if err != nil {
				t.Fatal(err)
			}
			defer clean()
			e := NewEngine(root)
			model, err := e.workerModel(context.Background(), target, overlay, "", ref)
			if err != nil {
				t.Fatalf("actual worker model: %v", err)
			}
			project, offline, cleanup, err := workerOfflineOverride(model, ref)
			if err != nil {
				t.Fatal(err)
			}
			defer cleanup()
			args := ramjetArgs(root, host, project, overlay, offline, "config", "--no-interpolate", "--no-env-resolution", "--format", "json", "go-ramjet")
			err = (ExecRunner{Dir: root}).Project(context.Background(), "docker", args, func(r io.Reader) error {
				var doc struct {
					Services map[string]map[string]json.RawMessage
				}
				if err := json.NewDecoder(r).Decode(&doc); err != nil {
					return err
				}
				s := doc.Services["go-ramjet"]
				var network string
				var ro bool
				var caps []string
				var logging struct{ Driver string }
				if json.Unmarshal(s["network_mode"], &network) != nil || network != "none" || json.Unmarshal(s["read_only"], &ro) != nil || !ro ||
					json.Unmarshal(s["cap_drop"], &caps) != nil || len(caps) != 1 || caps[0] != "ALL" || json.Unmarshal(s["logging"], &logging) != nil || logging.Driver != "none" {
					return errors.New("offline isolation not verified")
				}
				for _, key := range []string{"networks", "volumes", "ports", "env_file"} {
					if raw, ok := s[key]; ok && string(raw) != "[]" && string(raw) != "{}" && string(raw) != "null" {
						return errors.New("offline inherited network/mount/interface")
					}
				}
				return nil
			})
			if err != nil {
				t.Fatalf("actual offline isolation:%v", err)
			}
		})
	}
}
func TestWorkerIdleGuard(t *testing.T) {
	for _, tc := range []struct {
		raw string
		ok  bool
	}{
		{"PID COMMAND\n1 go-ramjet\n", true},
		{"PID COMMAND\n1 chrome\n", false},
		{"PID COMMAND\n1 renderer\n", false},
	} {
		got, err := workerProcessIdle(tc.raw)
		if err != nil || got != tc.ok {
			t.Fatal("process idle mismatch")
		}
	}
	for _, tc := range []struct {
		raw string
		ok  bool
	}{
		{"sl local_address rem_address st\n1: 00000000:5F88 00000000:0000 0A\n", true},
		{"sl local_address rem_address st\n1: 00000000:5F88 00000000:0000 01\n", false},
		{"sl local_address rem_address st\n1: 00000000:0001 00000000:0000 01\n", true},
	} {
		got, err := workerConnectionsIdle(tc.raw)
		if err != nil || got != tc.ok {
			t.Fatal("connection idle mismatch")
		}
	}
	e, _, _ := fixture(t)
	calls := 0
	if err := e.ramjetIdleSamples(context.Background(), Container{}, func(context.Context, Container) (bool, error) { calls++; return calls != 2, nil }); err != nil || calls != 8 {
		t.Fatalf("idle sequence did not require consecutive samples: %d %v", calls, err)
	}
	if err := e.ramjetIdleSamples(context.Background(), Container{}, func(context.Context, Container) (bool, error) { return false, nil }); err == nil {
		t.Fatal("busy worker passed")
	}
}

type workerTestRunner struct {
	base         *mock
	t            Target
	offlineCount int
	failure      string
}

func (r *workerTestRunner) selectedImage(args []string) (string, error) {
	for i := len(args) - 2; i >= 0; i-- {
		if args[i] == "-f" && filepath.IsAbs(args[i+1]) {
			raw, err := os.ReadFile(args[i+1])
			if err != nil {
				return "", err
			}
			var overlay struct {
				Services map[string]struct{ Image string }
			}
			if json.Unmarshal(raw, &overlay) != nil || overlay.Services["go-ramjet"].Image == "" {
				return "", errors.New("invalid selected worker overlay")
			}
			return overlay.Services["go-ramjet"].Image, nil
		}
	}
	return "", errors.New("missing selected worker overlay")
}
func (r *workerTestRunner) Run(ctx context.Context, quiet bool, name string, args ...string) ([]byte, error) {
	if name == "docker" && len(args) > 3 && args[0] == "image" && strings.Contains(args[3], "Volumes") {
		if r.failure == "image-volume" {
			return []byte("{\"/data\":{}}"), nil
		}
		return []byte("null"), nil
	}
	if name == "docker" && len(args) > 0 && args[0] == "compose" {
		r.base.commands = append(r.base.commands, append([]string{name}, args...))
		joined := strings.Join(args, " ")
		if strings.HasSuffix(joined, "run --rm --no-deps --pull never --no-TTY go-ramjet") {
			if !quiet || !strings.Contains(joined, "-p vpsctl-ramjet-check-") {
				r.base.t.Fatal("offline config check project not isolated")
			}
			var path string
			for i := len(args) - 2; i >= 0; i-- {
				if args[i] == "-f" {
					path = args[i+1]
					break
				}
			}
			data, err := os.ReadFile(path)
			if err != nil || !strings.Contains(string(data), "network_mode: none") || !strings.Contains(string(data), "read_only: true") || !strings.Contains(string(data), "cap_drop: [ALL]") || !strings.Contains(string(data), "volumes: !override []") || !strings.Contains(string(data), "logging: !override {driver: none}") {
				r.base.t.Fatal("offline check isolation incomplete")
			}
			r.offlineCount++
			if r.failure == "offline" {
				return nil, errors.New("synthetic offline check failed")
			}
			return nil, nil
		}
		ref, err := r.selectedImage(args)
		if err != nil {
			return nil, err
		}
		hash := newHash
		if ref == r.base.original {
			hash = oldHash
		} else if ref == r.base.tag {
			hash = restoredHash
		}
		if strings.HasSuffix(joined, "config --hash go-ramjet") {
			return []byte("go-ramjet " + hash), nil
		}
		if strings.HasSuffix(joined, "config --quiet") {
			if !quiet {
				r.base.t.Fatal("resolved worker config exposed")
			}
			return nil, nil
		}
		if !quiet || !strings.HasSuffix(joined, "up -d --no-deps --no-build --pull never --force-recreate go-ramjet") {
			r.base.t.Fatal("unsafe worker mutation vector")
		}
		m := r.base
		c := m.state[m.targetID]
		delete(m.state, m.targetID)
		if ref == m.tag {
			m.targetID = restoredID
			c.Image = oldImage
		} else {
			m.targetID = newID
			c.Image = newImage
		}
		c.ID = m.targetID
		c.Started = "new"
		c.ImageRef = ref
		c.ConfigHash = hash
		m.state[m.targetID] = c
		if r.failure == "recreate" && m.targetID == newID {
			return nil, errors.New("synthetic recreate failure")
		}
		return nil, nil
	}
	if name == "docker" && len(args) > 2 && args[0] == "inspect" && args[2] == workerRuntimeFormat {
		doc := workerFixtureModel(r.t.Host, r.base.candidate)
		s := doc["services"].(map[string]any)["go-ramjet"].(map[string]any)
		logging := s["logging"].(map[string]any)
		var mounts []map[string]any
		if r.t.Host == "b1" {
			mounts = []map[string]any{{"Type": "bind", "Source": graphqlTokenSource, "Destination": graphqlTokenTarget, "RW": false}}
		}
		return json.Marshal([]any{s["command"], true, "always", "json-file", logging["options"], "vps_default", mounts})
	}
	return r.base.Run(ctx, quiet, name, args...)
}
func (r *workerTestRunner) Project(_ context.Context, name string, args []string, project func(io.Reader) error) error {
	if name != "docker" || !strings.HasSuffix(strings.Join(args, " "), "config --no-interpolate --no-env-resolution --format json go-ramjet") {
		return errors.New("invalid worker projection")
	}
	ref, err := r.selectedImage(args)
	if err != nil {
		return err
	}
	doc := workerFixtureModel(r.t.Host, ref)
	if r.failure == "model" {
		doc["name"] = "wrong"
	}
	raw, _ := json.Marshal(doc)
	return project(strings.NewReader(string(raw)))
}
func TestGoRamjetReleaseGuardsAndRollback(t *testing.T) {
	for _, host := range []string{"b1", "home"} {
		for _, failure := range []string{"", "offline", "busy", "model", "edge", "mount", "native", "recreate", "image-volume"} {
			t.Run(host+"/"+failure, func(t *testing.T) {
				if host == "home" && (failure == "edge" || failure == "mount") {
					t.Skip("only B1 mounts edge credential")
				}
				e, m, _ := fixture(t)
				target, _ := FindTarget(host, "go-ramjet")
				if host == "home" {
					if err := os.WriteFile(filepath.Join(e.Root, "compose/home.yml"), []byte("fixture"), 0600); err != nil {
						t.Fatal(err)
					}
					e.HostAddress = func(host string) (bool, error) { return host == "home", nil }
				}
				m.service = "go-ramjet"
				m.original = target.Repository + "@" + oldImage
				m.candidate = target.Repository + "@" + newImage
				c := m.state[oldID]
				c.Service = "go-ramjet"
				c.ImageRef = m.original
				c.NativePort = ""
				m.state[oldID] = c
				r := &workerTestRunner{base: m, t: target, failure: failure}
				e.Runner = r
				quietCount := 0
				checks := workerChecks{
					probe: func(_ context.Context, c Container) error {
						if failure == "native" && c.ID == newID {
							return errors.New("new native unavailable")
						}
						if !healthy(c) {
							return errors.New("worker unready")
						}
						return nil
					},
					quiet: func(context.Context, Container) (bool, error) { quietCount++; return failure != "busy", nil },
					edge: func(context.Context) error {
						if host != "b1" {
							t.Fatal("Home edge credentials inspected")
						}
						if failure == "edge" {
							return errors.New("edge unavailable")
						}
						return nil
					},
					mount: func() error {
						if host != "b1" {
							t.Fatal("Home token mount inspected")
						}
						if failure == "mount" {
							return errors.New("token mount unavailable")
						}
						return nil
					},
				}
				p, err := Plan(target, m.candidate, oldImage, 1<<30, revision, revision)
				if err == nil {
					p, err = ConfigureApplicationCompatibility(p, revision, true)
				}
				if err != nil || !p.ApplySupported {
					t.Fatalf("worker plan unavailable %v", err)
				}
				result, err := e.goRamjetResolvedRelease(context.Background(), p, checks)
				switch failure {
				case "":
					if err != nil || !result.Accepted || result.RecoveryPending || m.targetID != newID || r.offlineCount != 1 || quietCount < 7 {
						t.Fatalf("worker release: %+v %v; offline=%d quiet=%d", result, err, r.offlineCount, quietCount)
					}
					rb, err := PlanRollback(target, result.RollbackRef, newImage, revision)
					if err != nil {
						t.Fatal(err)
					}
					result, err = e.goRamjetResolvedRollback(context.Background(), rb, checks)
					if err != nil || !result.RolledBack || !result.RecoveryPending || m.targetID != restoredID || r.offlineCount != 2 {
						t.Fatalf("worker rollback: %+v %v", result, err)
					}
				case "native", "recreate":
					if err == nil || !result.RolledBack || !result.RecoveryPending || m.targetID != restoredID {
						t.Fatalf("worker guarded rollback %+v %v", result, err)
					}
				default:
					if err == nil || result.Accepted || m.targetID != oldID {
						t.Fatalf("worker refused preflight %+v %v", result, err)
					}
					for _, args := range m.commands {
						if strings.Contains(strings.Join(args, " "), " up ") {
							t.Fatal("worker mutated after refused guard")
						}
					}
				}
			})
		}
	}

}
