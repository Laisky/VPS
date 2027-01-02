package ops

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
)

func fixtureOneAPIModel(transport string) map[string]any {
	env := map[string]string{
		"OTEL_EXPORTER_OTLP_HEADERS":  "Authorization=Bearer%20synthetic-test",
		"OTEL_EXPORTER_OTLP_ENDPOINT": oneAPIHTTP,
		"OTEL_EXPORTER_OTLP_INSECURE": "true",
		"DATABASE_URL":                "synthetic-unused",
	}
	service := map[string]any{"image": "ppcelery/one-api@" + newImage, "environment": env, "networks": map[string]any{"default": nil}}
	if transport == "https" {
		env["OTEL_EXPORTER_OTLP_ENDPOINT"] = oneAPIHTTPS
		env["OTEL_EXPORTER_OTLP_INSECURE"] = "false"
		env["OTEL_EXPORTER_OTLP_CERTIFICATE"] = oneAPICATarget
		service["extra_hosts"] = []string{"b1.snake-carp.ts.net=100.122.41.16"}
		service["volumes"] = []map[string]any{{"type": "bind", "source": oneAPICA, "target": oneAPICATarget, "read_only": true}}
	}
	return map[string]any{"name": "vps", "networks": map[string]any{"default": map[string]string{"name": "vps_default"}}, "services": map[string]any{"oneapi": service, "other": map[string]any{"environment": map[string]string{"TOKEN": "synthetic-other-unused"}}}}
}
func TestOneAPICandidateTransport(t *testing.T) {
	for _, kind := range []string{"http", "https"} {
		m := fixtureOneAPIModel(kind)
		raw, _ := json.Marshal(m)
		proof, err := parseOneAPIModel(strings.NewReader(string(raw)), "ppcelery/one-api@"+newImage, "synthetic-test")
		if err != nil || proof.kind != kind || proof.token != "synthetic-test" {
			t.Fatalf("%s profile: %v", kind, err)
		}
		encoded, _ := json.Marshal(proof)
		if strings.Contains(string(encoded), "synthetic-test") {
			t.Fatal("proof serialized private value")
		}
	}
}
func TestOneAPICandidateTransportRejectsUnexpectedModel(t *testing.T) {
	for _, name := range []string{"ref", "token", "unknown-otel", "cert", "alias", "network", "ca-rw", "https-alias", "duplicate-ca"} {
		t.Run(name, func(t *testing.T) {
			kind := "http"
			if name == "ca-rw" || name == "https-alias" || name == "duplicate-ca" {
				kind = "https"
			}
			m := fixtureOneAPIModel(kind)
			s := m["services"].(map[string]any)["oneapi"].(map[string]any)
			env := s["environment"].(map[string]string)
			switch name {
			case "ref":
				s["image"] = "ppcelery/one-api:latest"
			case "token":
				env["OTEL_EXPORTER_OTLP_HEADERS"] = "Authorization=Bearer%20other"
			case "unknown-otel":
				env["OTEL_EXPORTER_OTLP_PROTOCOL"] = "grpc"
			case "cert":
				env["OTEL_EXPORTER_OTLP_CERTIFICATE"] = oneAPICATarget
			case "alias":
				s["extra_hosts"] = []string{"observability-edge=127.0.0.1"}
			case "network":
				m["networks"] = map[string]any{"default": map[string]string{"name": "other"}}
			case "ca-rw":
				s["volumes"].([]map[string]any)[0]["read_only"] = false
			case "https-alias":
				s["extra_hosts"] = []string{"b1.snake-carp.ts.net=127.0.0.1"}
			case "duplicate-ca":
				volumes := s["volumes"].([]map[string]any)
				s["volumes"] = append(volumes, volumes[0])
			}
			raw, _ := json.Marshal(m)
			if _, err := parseOneAPIModel(strings.NewReader(string(raw)), "ppcelery/one-api@"+newImage, "synthetic-test"); err == nil {
				t.Fatal("invalid transport accepted")
			}
		})
	}
}

type fakeRoundTripper func(*http.Request) (*http.Response, error)

func (f fakeRoundTripper) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }
func TestOneAPIProbeSameResolvedTokenAndNoMetricData(t *testing.T) {
	calls := 0
	client := &http.Client{Transport: fakeRoundTripper(func(r *http.Request) (*http.Response, error) {
		calls++
		if r.URL.String() != oneAPIHTTP+"/v1/metrics" || r.Method != http.MethodPost || r.ContentLength != 0 {
			t.Fatal("unexpected fixed probe")
		}
		body, err := io.ReadAll(r.Body)
		if err != nil || len(body) != 0 {
			t.Fatal("nonempty probe")
		}
		status := http.StatusUnauthorized
		if calls == 2 {
			if r.Header.Get("Authorization") != "Bearer synthetic-test" {
				t.Fatal("same resolved token not passed")
			}
			status = http.StatusUnsupportedMediaType
		} else if r.Header.Get("Authorization") != "" {
			t.Fatal("anonymous request had authorization")
		}
		return &http.Response{StatusCode: status, Body: http.NoBody, Header: make(http.Header)}, nil
	}), CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	if err := verifyOneAPIOTLP(context.Background(), client, oneAPIHTTP+"/v1/metrics", "synthetic-test"); err != nil || calls != 2 {
		t.Fatal("expected exact 401/415 admission")
	}
	bad := &http.Client{Transport: fakeRoundTripper(func(*http.Request) (*http.Response, error) {
		return &http.Response{StatusCode: 200, Body: http.NoBody}, nil
	})}
	if err := verifyOneAPIOTLP(context.Background(), bad, oneAPIHTTP+"/v1/metrics", "synthetic-test"); err == nil {
		t.Fatal("unexpected success accepted")
	}
	if err := verifyOneAPIOTLP(context.Background(), bad, "https://other.invalid/v1/metrics", "synthetic-test"); err == nil {
		t.Fatal("arbitrary destination accepted")
	}
}

type edgeRunner struct{ mode string }

func (m edgeRunner) Run(_ context.Context, _ bool, name string, args ...string) ([]byte, error) {
	if name != "docker" {
		return nil, errors.New("unexpected command")
	}
	if args[0] == "ps" {
		if m.mode == "duplicate" {
			return []byte(oldID + "\n" + newID), nil
		}
		return []byte(oldID), nil
	}
	if args[0] != "inspect" {
		return nil, errors.New("unexpected docker command")
	}
	name, project, service, ip := "/observability-qualification-edge-1", "observability-qualification", "edge", "172.19.0.5"
	switch m.mode {
	case "other-owner":
		name = "/other"
	case "other-subnet":
		ip = "172.20.0.5"
	}
	return json.Marshal([]any{name, true, project, service, []string{"observability-edge"}, ip})
}
func TestOneAPIEdgeAddressUniqueAndBound(t *testing.T) {
	e := Engine{Runner: edgeRunner{}}
	ip, err := e.oneAPIEdgeAddress(context.Background())
	if err != nil || ip.String() != "172.19.0.5" {
		t.Fatal("qualified edge not found")
	}
	for _, mode := range []string{"duplicate", "other-owner", "other-subnet"} {
		e.Runner = edgeRunner{mode}
		if _, err := e.oneAPIEdgeAddress(context.Background()); err == nil {
			t.Fatal("unqualified edge accepted")
		}
	}
}

type oneAPITestRunner struct {
	base        *mock
	model       map[string]any
	projected   bool
	drift       bool
	releaseMode bool
}

func (r *oneAPITestRunner) Run(ctx context.Context, quiet bool, name string, args ...string) ([]byte, error) {
	if r.releaseMode && name == "docker" && len(args) > 0 && args[0] == "compose" {
		r.base.commands = append(r.base.commands, append([]string{name}, args...))
		joined := strings.Join(args, " ")
		if !strings.HasPrefix(joined, strings.Join(oneAPIComposeArgs(r.base.root), " ")) {
			r.base.t.Fatal("wrong OneAPI selected compose")
		}
		ref, err := r.base.overlayRef(args)
		if err != nil {
			return nil, err
		}
		hash := newHash
		if ref == r.base.original {
			hash = oldHash
		} else if ref == r.base.tag {
			hash = restoredHash
		}
		if strings.HasSuffix(joined, "config --hash oneapi") {
			return []byte("oneapi " + hash), nil
		}
		if !quiet || !strings.HasSuffix(joined, "up -d --no-deps --no-build --force-recreate --timeout 420 --pull never oneapi") {
			r.base.t.Fatal("unsafe OneAPI mutation vector")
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
		c.ConfigHash = hash
		c.ImageRef = ref
		m.state[m.targetID] = c
		if m.failure == "recreate" && m.targetID == newID {
			return nil, errors.New("synthetic recreate failure")
		}
		if m.failure == "sibling" && m.targetID == newID {
			other := m.state[siblingID]
			other.Restarts++
			m.state[siblingID] = other
		}
		return nil, nil
	}
	return r.base.Run(ctx, quiet, name, args...)
}
func (r *oneAPITestRunner) Project(_ context.Context, name string, args []string, project func(io.Reader) error) error {
	prefix := strings.Join(oneAPIComposeArgs(r.base.root), " ")
	joined := strings.Join(args, " ")
	if name != "docker" || !strings.HasPrefix(joined, prefix) || !strings.HasSuffix(joined, "config --format json oneapi") {
		r.base.t.Fatal("unexpected model vector")
	}
	r.projected = true
	if r.releaseMode {
		ref, err := r.base.overlayRef(args)
		if err != nil {
			return err
		}
		r.model["services"].(map[string]any)["oneapi"].(map[string]any)["image"] = ref
	}
	raw, _ := json.Marshal(r.model)
	if r.drift {
		c := r.base.state[siblingID]
		c.Restarts++
		r.base.state[siblingID] = c
	}
	return project(strings.NewReader(string(raw)))
}
func TestOneAPIResolvedPreflightNoMutation(t *testing.T) {
	for _, failure := range []string{"", "model", "transport", "source", "revision", "disk", "drift", "token"} {
		t.Run(failure, func(t *testing.T) {
			e, m, _ := fixture(t)
			target, err := FindTarget("b1", "oneapi")
			if err != nil {
				t.Fatal(err)
			}
			m.candidate = target.Repository + "@" + newImage
			m.original = target.Repository + "@" + oldImage
			m.pulled = true
			c := m.state[oldID]
			c.Service = target.Service
			c.ImageRef = m.original
			c.NativePort = ""
			m.state[oldID] = c
			r := &oneAPITestRunner{base: m, model: fixtureOneAPIModel("http"), drift: failure == "drift"}
			e.Runner = r
			p, err := Plan(target, m.candidate, oldImage, 1<<30, revision)
			if err != nil {
				t.Fatal(err)
			}
			imageSource, token := revision, "synthetic-test"
			switch failure {
			case "model":
				r.model["name"] = "wrong"
			case "source":
				p.ExpectedSource = strings.Repeat("7", 40)
			case "revision":
				imageSource = strings.Repeat("8", 40)
			case "disk":
				e.Disk = func(string) (uint64, uint64, error) { return 40 << 30, 8 << 30, nil }
			case "token":
				token = "wrong header!"
			}
			probe := func(_ context.Context, url string) error {
				if url != oneAPINative && url != oneAPIPublic {
					t.Fatal("unexpected health probe")
				}
				return nil
			}
			check := func(_ context.Context, p oneAPITransport) error {
				if p.token != "synthetic-test" || p.kind != "http" {
					t.Fatal("proof mismatch")
				}
				if failure == "transport" {
					return errors.New("telemetry authentication failed")
				}
				return nil
			}
			setImage := func(s string) error {
				if s != m.candidate {
					t.Fatal("candidate identity mismatch")
				}
				return nil
			}
			got, err := e.oneAPIResolvedPreflight(context.Background(), p, imageSource, token, probe, check, setImage)
			if failure == "" {
				if err != nil || !got.PreflightVerified || !got.ImageStagedAndVerified || !got.SiblingsUnchanged || !got.TelemetryAdmissionVerified || !r.projected {
					t.Fatalf("preflight: %+v %v", got, err)
				}
				raw, _ := json.Marshal(got)
				if strings.Contains(string(raw), "synthetic-test") {
					t.Fatal("credential serialized in evidence")
				}
			} else if err == nil || got.PreflightVerified {
				t.Fatalf("preflight accepted failure %s", failure)
			}
			for _, argv := range m.commands {
				for _, arg := range argv {
					if arg == "pull" || arg == "up" || arg == "tag" {
						t.Fatal("preflight mutated")
					}
				}
			}
		})
	}
}
func TestVaultChildInheritsNoStaleResolvedInputs(t *testing.T) {
	env := cleanVaultInputs([]string{"PATH=/bin", "OP_SERVICE_ACCOUNT_TOKEN=synthetic-auth", "EDGE_TOKEN=stale", "ONEAPI_IMAGE=stale", "VPS_OP_FIXTURE=stale", "VPS_RESOLVED_FIXTURE=stale", "HOME=/tmp/fixture"})
	if strings.Join(env, ",") != "PATH=/bin,OP_SERVICE_ACCOUNT_TOKEN=synthetic-auth,HOME=/tmp/fixture" {
		t.Fatal("inherited stale values or removed required native authentication")
	}
}
func TestPrivateProjectionReturnsOnlyGenericFailure(t *testing.T) {
	err := (ExecRunner{Dir: t.TempDir()}).Project(context.Background(), "printf", []string{"synthetic-secret-value"}, func(r io.Reader) error {
		data, err := io.ReadAll(r)
		if err != nil || string(data) != "synthetic-secret-value" {
			t.Fatal("expected test projection")
		}
		return errors.New("synthetic-secret-value")
	})
	if err == nil || strings.Contains(err.Error(), "synthetic-secret-value") {
		t.Fatal("projection leaked value")
	}
}

func TestActualOneAPIProjection(t *testing.T) {
	if os.Getenv("VPSCTL_COMPOSE_TEST") != "1" {
		t.Skip("set VPSCTL_COMPOSE_TEST=1 for real resolved Compose fixture")
	}
	root := t.TempDir()
	if err := os.MkdirAll(filepath.Join(root, "compose/overlays/b1"), 0700); err != nil {
		t.Fatal(err)
	}
	// Exercise actual checked-in OneAPI overlays, but only synthetic base/users/env.
	for _, name := range []string{"one-api.yml", "one-api-image.yml"} {
		raw, err := os.ReadFile(filepath.Join("../../../../compose/overlays/b1", name))
		if err != nil {
			t.Fatal(err)
		}
		if err = os.WriteFile(filepath.Join(root, "compose/overlays/b1", name), raw, 0600); err != nil {
			t.Fatal(err)
		}
	}
	base := "services:\n  oneapi:\n    image: ppcelery/one-api:fixture\n    depends_on: [postgres]\n    environment:\n      SQL_DSN: synthetic-only\n  postgres:\n    image: postgres:fixture\n    environment:\n      POSTGRES_PASSWORD: synthetic-other\n"
	if err := os.WriteFile(filepath.Join(root, "compose/b1.yml"), []byte(base), 0600); err != nil {
		t.Fatal(err)
	}
	ref := "ppcelery/one-api@" + newImage
	t.Setenv("ONEAPI_IMAGE", ref)
	t.Setenv("EDGE_TOKEN", "synthetic-test")
	var proof oneAPITransport
	err := (ExecRunner{Dir: root}).Project(context.Background(), "docker", oneAPIComposeArgs(root, "config", "--format", "json", "oneapi"), func(r io.Reader) error {
		var err error
		proof, err = parseOneAPIModel(r, ref, "synthetic-test")
		return err
	})
	if err != nil || proof.kind != "http" || proof.token != "synthetic-test" {
		t.Fatal("actual resolved OneAPI Compose projection failed")
	}
	e := Engine{Root: root, Runner: ExecRunner{Dir: root}}
	driver, err := e.oneAPIDriver(ReleasePlan{Target: Target{Host: "b1", Service: "oneapi", Repository: "ppcelery/one-api", Profile: "application-workflow", Probe: oneAPINative}, ExpectedSource: revision, ImageSource: revision}, "synthetic-test", func(context.Context, string) error { return nil }, func(context.Context, oneAPITransport) error { return nil })
	if err != nil {
		t.Fatal(err)
	}
	hash, err := driver.modelHash(context.Background(), "")
	if err != nil || !validConfigHash(hash) {
		t.Fatalf("actual compose hash:%v", err)
	}
	overlay, cleanup, err := writeOverlay(Target{Service: "oneapi"}, "ppcelery/one-api@"+oldImage)
	if err != nil {
		t.Fatal(err)
	}
	defer cleanup()
	prior, err := driver.modelHash(context.Background(), overlay)
	if err != nil || prior == hash || !validConfigHash(prior) {
		t.Fatalf("actual rollback model hash:%v", err)
	}
	if err = driver.validateRollback(context.Background(), "ppcelery/one-api@"+oldImage, overlay); err != nil {
		t.Fatalf("actual rollback projection:%v", err)
	}

}

func oneAPIReleaseFixture(t *testing.T) (Engine, *mock, *oneAPITestRunner, Target, ReleasePlan) {
	e, m, _ := fixture(t)
	target, err := FindTarget("b1", "oneapi")
	if err != nil {
		t.Fatal(err)
	}
	m.service = "oneapi"
	m.candidate = target.Repository + "@" + newImage
	m.original = target.Repository + "@" + oldImage
	c := m.state[oldID]
	c.Service = target.Service
	c.ImageRef = m.original
	c.NativePort = ""
	m.state[oldID] = c
	r := &oneAPITestRunner{base: m, model: fixtureOneAPIModel("http"), releaseMode: true}
	e.Runner = r
	p, err := Plan(target, m.candidate, oldImage, 1<<30, revision, revision)
	if err == nil {
		p, err = ConfigureApplicationCompatibility(p, revision, true)
	}
	if err != nil || !p.ApplySupported {
		t.Fatalf("oneapi plan %v", err)
	}
	return e, m, r, target, p
}
func TestOneAPINativeReleaseAndRecovery(t *testing.T) {
	for _, failure := range []string{"", "native", "recreate", "sibling", "admission", "image-source"} {
		t.Run(failure, func(t *testing.T) {
			e, m, _, target, p := oneAPIReleaseFixture(t)
			m.failure = failure
			if failure == "image-source" {
				p.ImageSource = strings.Repeat("8", 40)
			}
			probe := func(_ context.Context, url string) error {
				if url != oneAPINative && url != oneAPIPublic {
					t.Fatal("unexpected probe")
				}
				if failure == "native" && m.targetID == newID {
					return errors.New("unhealthy new runtime")
				}
				return nil
			}
			probeTransport := func(_ context.Context, proof oneAPITransport) error {
				if proof.kind != "http" || proof.token != "synthetic-test" {
					t.Fatal("bad preflight token")
				}
				if failure == "admission" {
					return errors.New("invalid OTLP admission")
				}
				return nil
			}
			setImage := func(ref string) error {
				if ref != m.candidate {
					return errors.New("unexpected image")
				}
				return nil
			}
			res, err := e.oneAPIReleaseWithToken(context.Background(), p, "synthetic-test", probe, probeTransport, setImage)
			switch failure {
			case "":
				if err != nil || !res.Accepted || res.RecoveryPending || m.targetID != newID || e.checkApplicationActive(target, m.state[newID]) != nil {
					t.Fatalf("release %+v %v", res, err)
				}
				rb, err := PlanRollback(target, res.RollbackRef, newImage, revision)
				if err != nil {
					t.Fatal(err)
				}
				res, err = e.oneAPIRollbackWithToken(context.Background(), rb, "synthetic-test", probe, probeTransport, func(ref string) error {
					if ref != rb.RollbackRef {
						t.Fatal("wrong local pin")
					}
					return nil
				})
				if err != nil || !res.Accepted || !res.RolledBack || !res.RecoveryPending || m.targetID != restoredID {
					t.Fatalf("rollback %+v %v", res, err)
				}
				if err = e.oneAPIRecoveryClearWithToken(context.Background(), target, oldImage, revision, "synthetic-test", probe, probeTransport, func(ref string) error { return nil }); err != nil || e.noRecovery("b1") != nil {
					t.Fatalf("recovery clear %v", err)
				}
			case "admission", "image-source":
				if err == nil || res.Accepted || m.targetID != oldID || res.RecoveryPending {
					t.Fatalf("pre-mutation failure %+v %v", res, err)
				}
				for _, args := range m.commands {
					if strings.Contains(strings.Join(args, " "), " up ") {
						t.Fatal("unqualified candidate recreated")
					}
				}
			default:
				if err == nil || res.Accepted || !res.RolledBack || !res.RecoveryPending || m.targetID != restoredID {
					t.Fatalf("guarded rollback %+v %v", res, err)
				}
				if e.checkApplicationActive(target, m.state[restoredID]) != nil || e.noRecovery("b1") == nil {
					t.Fatal("prior receipt or recovery guard absent")
				}
			}
		})
	}
}

func TestCaptureOneAPIPlanFromExactRunningSource(t *testing.T) {
	e, m, _, target, p := oneAPIReleaseFixture(t)
	got, err := e.CapturePlan(context.Background(), target, p.Image, p.ExpectedSource, p.ImageSource, p.BudgetBytes, true)
	if err != nil || got.ExpectedCurrent != oldImage || got.PriorImageSource != revision || !got.RollbackCompatible || !got.ApplySupported {
		t.Fatalf("captured plan: %+v %v", got, err)
	}
	got, err = e.CapturePlan(context.Background(), target, p.Image, p.ExpectedSource, p.ImageSource, p.BudgetBytes, false)
	if err != nil || got.ApplySupported {
		t.Fatal("unreviewed schema compatibility accepted")
	}
	for _, args := range m.commands {
		for _, arg := range args {
			if arg == "pull" || arg == "up" || arg == "tag" {
				t.Fatal("plan capture mutated")
			}
		}
	}
}
func TestOneAPICompatibilityCannotBeOmittedOrForged(t *testing.T) {
	e, m, _, target, p := oneAPIReleaseFixture(t)
	probe := func(context.Context, string) error { return nil }
	auth := func(context.Context, oneAPITransport) error { return nil }
	set := func(string) error { return nil }
	p.RollbackCompatible = false
	if _, err := e.oneAPIReleaseWithToken(context.Background(), p, "synthetic-test", probe, auth, set); err == nil {
		t.Fatal("missing rollback compatibility admitted")
	}
	p.RollbackCompatible = true
	p.PriorImageSource = strings.Repeat("4", 40)
	if _, err := e.oneAPIReleaseWithToken(context.Background(), p, "synthetic-test", probe, auth, set); err == nil {
		t.Fatal("prior source mismatch admitted")
	}
	if m.targetID != oldID {
		t.Fatal("target mutated")
	}
	p.PriorImageSource = revision
	if res, err := e.oneAPIReleaseWithToken(context.Background(), p, "synthetic-test", probe, auth, set); err != nil || !res.Accepted {
		t.Fatal("fixture release failed")
	}
	// Deliberately mutate a private receipt to mimic a different/unreviewed
	// previously pinned version; explicit rollback must not accept it.
	var active applicationActive
	path := e.applicationActivePath(target)
	if err := readJSON(path, &active); err != nil {
		t.Fatal(err)
	}
	previous := active.RollbackRef
	active.RollbackRef = rollbackRef(target, "sha256:"+strings.Repeat("9", 64))
	if err := atomicJSON(path, active); err != nil {
		t.Fatal(err)
	}
	rb, err := PlanRollback(target, previous, newImage, revision)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = e.oneAPIRollbackWithToken(context.Background(), rb, "synthetic-test", probe, auth, set); err == nil {
		t.Fatal("unreviewed older pin rollback accepted")
	}
	if m.targetID != newID {
		t.Fatal("runtime moved despite unqualified rollback")
	}
}

func TestActualPinnedHTTPAndTLSAdmission(t *testing.T) {
	for _, secure := range []bool{false, true} {
		t.Run(fmt.Sprint(secure), func(t *testing.T) {
			var calls atomic.Int32
			handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				n := calls.Add(1)
				if r.Method != http.MethodPost || r.URL.Path != "/v1/metrics" || r.ContentLength != 0 {
					t.Error("unexpected telemetry fixture request")
				}
				if n == 1 && r.Header.Get("Authorization") == "" {
					w.WriteHeader(http.StatusUnauthorized)
					return
				}
				if n == 2 && r.Header.Get("Authorization") == "Bearer synthetic-test" {
					w.WriteHeader(http.StatusUnsupportedMediaType)
					return
				}
				w.WriteHeader(http.StatusForbidden)
			})
			var srv *httptest.Server
			var tlsConfig *tls.Config
			endpoint := oneAPIHTTP
			if secure {
				srv = httptest.NewTLSServer(handler)
				endpoint = oneAPIHTTPS
				root := x509.NewCertPool()
				root.AddCert(srv.Certificate())
				name := ""
				if len(srv.Certificate().DNSNames) > 0 {
					name = srv.Certificate().DNSNames[0]
				} else {
					name = srv.Certificate().IPAddresses[0].String()
				}
				tlsConfig = &tls.Config{RootCAs: root, ServerName: name, MinVersion: tls.VersionTLS12}
			} else {
				srv = httptest.NewServer(handler)
			}
			defer srv.Close()
			address := strings.TrimPrefix(strings.TrimPrefix(srv.URL, "https://"), "http://")
			client, done := pinnedTelemetryClient(address, tlsConfig)
			defer done()
			if err := verifyOneAPIOTLP(context.Background(), client, endpoint+"/v1/metrics", "synthetic-test"); err != nil || calls.Load() != 2 {
				t.Fatalf("actual pinned admission %v", err)
			}
			if secure {
				bad, cleanup := pinnedTelemetryClient(address, &tls.Config{RootCAs: x509.NewCertPool(), ServerName: "wrong.invalid", MinVersion: tls.VersionTLS12})
				defer cleanup()
				if err := verifyOneAPIOTLP(context.Background(), bad, endpoint+"/v1/metrics", "synthetic-test"); err == nil {
					t.Fatal("untrusted CA/SNI accepted")
				}
			}
		})
	}
}
