package ops

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

func graphqlFixtureModel(root, ref string) map[string]any {
	return map[string]any{"name": "vps", "networks": map[string]any{"default": map[string]string{"name": "vps_default"}}, "services": map[string]any{"graphql": map[string]any{
		"image": ref, "restart": "unless-stopped", "ports": []map[string]any{{"host_ip": "100.122.41.16", "published": "17800", "target": 17800, "protocol": "tcp", "mode": "ingress"}},
		"env_file":    []map[string]any{{"path": filepath.Join(root, "configs/b1/graphql/runtime.env"), "required": true}},
		"environment": map[string]string{"APP_LOG_OTLP_ALLOW_PRIVATE_HTTP": "true", "APP_LOG_OTLP_ENDPOINT": oneAPIHTTP, "APP_LOG_OTLP_ENV": "production", "APP_LOG_OTLP_HOST": "b1", "APP_LOG_OTLP_TOKEN_FILE": graphqlTokenTarget, "APP_TRACE_OTLP_ENABLED": "true"},
		"volumes":     []map[string]any{{"type": "bind", "source": graphqlTokenSource, "target": graphqlTokenTarget, "read_only": true, "bind": map[string]any{"create_host_path": false}}},
		"networks":    map[string]any{"default": nil},
	}}}
}
func TestGraphQLModelPolicy(t *testing.T) {
	root := t.TempDir()
	ref := "ppcelery/laisky-blog-graphql@" + newImage
	for _, failure := range []string{"", "writable", "auto-create", "missing-bind-setting", "network", "token-path", "extra-env", "privileged", "port", "image"} {
		model := graphqlFixtureModel(root, ref)
		s := model["services"].(map[string]any)["graphql"].(map[string]any)
		v := s["volumes"].([]map[string]any)[0]
		switch failure {
		case "writable":
			v["read_only"] = false
		case "auto-create":
			v["bind"].(map[string]any)["create_host_path"] = true
		case "missing-bind-setting":
			v["bind"] = map[string]any{}
		case "network":
			s["networks"] = map[string]any{"other": nil}
		case "token-path":
			s["environment"].(map[string]string)["APP_LOG_OTLP_TOKEN_FILE"] = "/unqualified"
		case "extra-env":
			s["environment"].(map[string]string)["APP_LOG_OTLP_HEADERS"] = "synthetic"
		case "privileged":
			s["privileged"] = true
		case "port":
			s["ports"].([]map[string]any)[0]["published"] = "9999"
		case "image":
			s["image"] = "latest"
		}
		raw, _ := json.Marshal(model)
		err := parseGraphQLModel(strings.NewReader(string(raw)), root, ref)
		if (failure == "") != (err == nil) {
			t.Fatalf("%s model validation %v", failure, err)
		}
	}
}
func TestActualGraphQLCanonicalModel(t *testing.T) {
	if os.Getenv("VPSCTL_COMPOSE_TEST") != "1" {
		t.Skip("set VPSCTL_COMPOSE_TEST=1 for actual no-secret Compose fixture")
	}
	root, err := filepath.Abs("../../../../")
	if err != nil {
		t.Fatal(err)
	}
	target, _ := FindTarget("b1", "graphql")
	ref := target.Repository + "@" + newImage
	overlay, cleanup, err := writeOverlay(target, ref)
	if err != nil {
		t.Fatal(err)
	}
	defer cleanup()
	args := graphqlArgs(root, overlay, "", "config", "--no-interpolate", "--no-env-resolution", "--format", "json", "graphql")
	if err = (ExecRunner{Dir: root}).Project(context.Background(), "docker", args, func(r io.Reader) error { return parseGraphQLModel(r, root, ref) }); err != nil {
		t.Fatalf("actual canonical GraphQL model %v", err)
	}
}
func TestGraphQLMCPActualReadinessProtocol(t *testing.T) {
	for _, failure := range []string{"", "wrong-id", "version", "missing-tool", "public-cache", "session", "error", "content-type", "oversize"} {
		t.Run(failure, func(t *testing.T) {
			calls := 0
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				calls++
				if r.Method != "POST" || r.URL.Path != "/.well-known/mcp" || r.Header.Get("Mcp-Protocol-Version") != graphqlProtocolVersion {
					t.Error("incorrect readiness protocol")
				}
				var req struct {
					Method string `json:"method"`
				}
				if json.NewDecoder(r.Body).Decode(&req) != nil {
					t.Error("invalid request")
				}
				w.Header().Set("Content-Type", "application/json")
				if failure == "content-type" {
					w.Header().Set("Content-Type", "text/html")
				}
				if failure == "session" {
					w.Header().Set("Mcp-Session-Id", "synthetic")
				}
				if failure == "oversize" {
					_, _ = w.Write([]byte(strings.Repeat("x", (1<<20)+1)))
					return
				}
				result := map[string]any{"resultType": "complete", "supportedVersions": []string{graphqlProtocolVersion}, "_meta": map[string]any{"io.modelcontextprotocol/serverInfo": map[string]string{"name": "fixture"}}, "cacheScope": "private"}
				if failure == "version" {
					result["supportedVersions"] = []string{"older"}
				}
				if req.Method == "tools/list" {
					var tools []map[string]string
					for _, name := range graphqlRequiredTools {
						if failure == "missing-tool" && name == "file_read" {
							continue
						}
						tools = append(tools, map[string]string{"name": name})
					}
					result["tools"] = tools
					if failure == "public-cache" {
						result["cacheScope"] = "public"
					}
				}
				payload := map[string]any{"jsonrpc": "2.0", "id": 1, "result": result}
				if failure == "wrong-id" {
					payload["id"] = "1"
				}
				if failure == "error" {
					payload["error"] = nil
				}
				_ = json.NewEncoder(w).Encode(payload)
			}))
			defer server.Close()
			client, cleanup := pinnedTelemetryClient(strings.TrimPrefix(server.URL, "http://"), nil)
			defer cleanup()
			err := verifyGraphQLMCP(context.Background(), client, netip.MustParseAddr("172.19.0.2"))
			if (failure == "") != (err == nil) {
				t.Fatalf("GraphQL MCP readiness %s: %v", failure, err)
			}
			if failure == "" && calls != 2 {
				t.Fatal("did not exercise both read-only methods")
			}
		})
	}
}

type graphQLTestRunner struct {
	base                    *mock
	badModel, missingSource bool
}

func (r *graphQLTestRunner) selectedImage(args []string) (string, error) {
	for i := len(args) - 2; i >= 0; i-- {
		if args[i] == "-f" && filepath.IsAbs(args[i+1]) {
			raw, err := os.ReadFile(args[i+1])
			if err != nil {
				return "", err
			}
			var overlay struct {
				Services map[string]struct{ Image string }
			}
			if json.Unmarshal(raw, &overlay) != nil || overlay.Services["graphql"].Image == "" {
				return "", errors.New("invalid fixture overlay")
			}
			return overlay.Services["graphql"].Image, nil
		}
	}
	return "", errors.New("missing immutable selected image overlay")
}
func (r *graphQLTestRunner) Run(ctx context.Context, quiet bool, name string, args ...string) ([]byte, error) {
	if name == "docker" && len(args) > 0 && args[0] == "compose" {
		r.base.commands = append(r.base.commands, append([]string{name}, args...))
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
		joined := strings.Join(args, " ")
		if strings.HasSuffix(joined, "config --hash graphql") {
			return []byte("graphql " + hash), nil
		}
		if strings.HasSuffix(joined, "config --quiet") {
			if !quiet {
				r.base.t.Fatal("resolved config exposed")
			}
			return nil, nil
		}
		if !quiet || !strings.HasSuffix(joined, "up -d --no-deps --no-build --pull never --force-recreate --wait --wait-timeout 120 graphql") {
			r.base.t.Fatal("unsafe GraphQL mutation vector")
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
		if m.failure == "recreate" && m.targetID == newID {
			return nil, errors.New("synthetic recreate failure")
		}
		return nil, nil
	}
	if r.missingSource && name == "docker" && len(args) > 0 && args[0] == "image" && args[len(args)-1] == oldImage {
		return json.Marshal([]any{oldImage, "linux", runtime.GOARCH, nil, ""})
	}
	return r.base.Run(ctx, quiet, name, args...)
}
func (r *graphQLTestRunner) Project(_ context.Context, name string, args []string, project func(io.Reader) error) error {
	if name != "docker" || !strings.HasSuffix(strings.Join(args, " "), "config --no-interpolate --no-env-resolution --format json graphql") {
		return errors.New("wrong GraphQL projection")
	}
	ref, err := r.selectedImage(args)
	if err != nil {
		return err
	}
	model := graphqlFixtureModel(r.base.root, ref)
	if r.badModel {
		model["name"] = "wrong"
	}
	raw, _ := json.Marshal(model)
	return project(strings.NewReader(string(raw)))
}
func TestGraphQLReleaseCandidateRollbackAndSourceFence(t *testing.T) {
	for _, failure := range []string{"", "native", "recreate", "model", "missing-source", "mount", "edge"} {
		t.Run(failure, func(t *testing.T) {
			e, m, _ := fixture(t)
			target, _ := FindTarget("b1", "graphql")
			m.service = "graphql"
			m.candidate = target.Repository + "@" + newImage
			m.original = target.Repository + ":latest"
			m.failure = failure
			c := m.state[oldID]
			c.Service = target.Service
			c.ImageRef = m.original
			c.NativePort = ""
			m.state[oldID] = c
			e.Runner = &graphQLTestRunner{base: m, badModel: failure == "model", missingSource: failure == "missing-source"}
			plan, err := Plan(target, m.candidate, oldImage, 1<<30, revision, revision)
			if err == nil {
				plan, err = ConfigureApplicationCompatibility(plan, revision, true)
			}
			if err != nil || !plan.ApplySupported {
				t.Fatal("GraphQL candidate contract not qualified")
			}
			probe := func(_ context.Context, c Container) error {
				if failure == "native" && c.ID == newID {
					return errors.New("synthetic native failure")
				}
				if !healthy(c) {
					return errors.New("unhealthy")
				}
				return nil
			}
			edge := func(context.Context) error {
				if failure == "edge" {
					return errors.New("edge failure")
				}
				return nil
			}
			mount := func() error {
				if failure == "mount" {
					return errors.New("missing mount")
				}
				return nil
			}
			result, err := e.graphqlReleaseResolved(context.Background(), plan, probe, edge, mount)
			switch failure {
			case "":
				if err != nil || !result.Accepted || result.RecoveryPending || m.targetID != newID || e.checkApplicationActive(target, m.state[newID]) != nil {
					t.Fatalf("GraphQL release %+v %v", result, err)
				}
				rb, err := PlanRollback(target, result.RollbackRef, newImage, revision)
				if err != nil {
					t.Fatal(err)
				}
				result, err = e.graphqlRollbackResolved(context.Background(), rb, probe, edge, mount)
				if err != nil || !result.RolledBack || !result.RecoveryPending || m.targetID != restoredID {
					t.Fatalf("GraphQL rollback %+v %v", result, err)
				}
			case "native", "recreate":
				if err == nil || !result.RolledBack || !result.RecoveryPending || m.targetID != restoredID {
					t.Fatalf("GraphQL rollback %+v %v", result, err)
				}
			default:
				if err == nil || result.Accepted || m.targetID != oldID {
					t.Fatalf("GraphQL refused preflight %+v %v", result, err)
				}
				for _, args := range m.commands {
					if strings.Contains(strings.Join(args, " "), " up ") {
						t.Fatal("invalid GraphQL candidate mutated runtime")
					}
				}
			}
		})
	}
}
