package ops

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"text/template"
	"time"
)

var oldImage = "sha256:" + strings.Repeat("a", 64)
var newImage = "sha256:" + strings.Repeat("b", 64)
var oldID = strings.Repeat("c", 64)
var newID = strings.Repeat("d", 64)
var siblingID = strings.Repeat("e", 64)
var restoredID = strings.Repeat("f", 64)
var revision = strings.Repeat("1", 40)
var oldHash = strings.Repeat("2", 64)
var newHash = strings.Repeat("3", 64)
var restoredHash = strings.Repeat("4", 64)

type mock struct {
	t                                           *testing.T
	root, service                               string
	state                                       map[string]Container
	commands                                    [][]string
	targetID, tag, failure, candidate, original string
	pulled                                      bool
}

func (m *mock) overlayRef(args []string) (string, error) {
	for i, v := range args {
		if v == "-f" && i+1 < len(args) && filepath.IsAbs(args[i+1]) {
			raw, err := os.ReadFile(args[i+1])
			if err != nil {
				return "", err
			}
			var d struct {
				Services map[string]struct{ Image string }
			}
			if json.Unmarshal(raw, &d) != nil || len(d.Services) != 1 {
				return "", errors.New("bad overlay")
			}
			return d.Services[m.service].Image, nil
		}
	}
	return m.candidate, nil
}

func (m *mock) Run(_ context.Context, quiet bool, name string, args ...string) ([]byte, error) {
	m.commands = append(m.commands, append([]string{name}, args...))
	switch name {
	case "git":
		switch strings.Join(args, " ") {
		case "rev-parse --show-toplevel":
			return []byte(m.root), nil
		case "remote get-url origin":
			return []byte("https://github.com/Laisky/VPS.git"), nil
		case "diff --quiet --", "diff --cached --quiet --":
			return nil, nil
		case "rev-parse HEAD":
			return []byte(revision), nil
		}
	case "/fake/op":
		joined := strings.Join(args, " ")
		if !strings.Contains(joined, " --env-file=./configs/b1/test.env ") || !strings.Contains(joined, " docker --host "+localDocker+" compose ") {
			m.t.Fatalf("bad vault vector: %s", joined)
		}
		ref, err := m.overlayRef(args)
		if err != nil {
			return nil, err
		}
		hash := newHash
		if ref == m.original {
			hash = oldHash
		} else if ref == m.tag {
			hash = restoredHash
		}
		if strings.Contains(joined, " config --hash ") {
			if quiet {
				m.t.Fatal("config hash must be captured")
			}
			return []byte(m.service + " " + hash), nil
		}
		if !quiet {
			m.t.Fatal("secret-bearing operation must be quiet")
		}
		if strings.Contains(joined, " up ") {
			if !strings.HasSuffix(joined, "up -d --no-deps --no-build --pull never --force-recreate "+m.service) {
				m.t.Fatal("unsafe apply vector")
			}
			prev := m.state[m.targetID]
			delete(m.state, m.targetID)
			if ref == m.tag {
				m.targetID = restoredID
				prev.Image = oldImage
			} else {
				m.targetID = newID
				prev.Image = newImage
			}
			prev.ID, prev.Started, prev.ImageRef, prev.ConfigHash = m.targetID, "new", ref, hash
			m.state[m.targetID] = prev
			if m.failure == "recreate" && m.targetID == newID {
				return nil, errors.New("simulated apply failure")
			}
			if m.failure == "sibling" && m.targetID == newID {
				s := m.state[siblingID]
				s.Restarts++
				m.state[siblingID] = s
			}
		}
		return nil, nil
	case "docker":
		if len(args) == 0 {
			return nil, errors.New("args")
		}
		switch args[0] {
		case "info":
			return json.Marshal([]string{"b1", "/var/lib/docker", "linux"})
		case "compose":
			target, _ := FindTarget("b1", m.service)
			profile, _ := staticProfile(target)
			model := map[string]any{
				"image": m.candidate, "restart": profile.restart, "ports": []map[string]any{{"host_ip": "100.122.41.16", "published": profile.published, "target": profile.containerPort, "protocol": "tcp", "mode": "ingress"}},
				"networks": map[string]any{"default": nil}, "sysctls": map[string]string{"net.mptcp.enabled": "0"}, "logging": map[string]any{"driver": "json-file", "options": map[string]string{"max-size": "50m"}},
			}
			if profile.envFile != "" {
				model["env_file"] = []map[string]any{{"path": filepath.Join(m.root, profile.envFile), "required": true}}
			}
			if profile.dns {
				model["dns"] = []string{"1.1.1.1", "8.8.8.8"}
			}
			return json.Marshal(map[string]any{"name": "vps", "networks": map[string]any{"default": map[string]any{"name": "vps_default"}}, "services": map[string]any{m.service: model}})
		case "ps":
			var ids []string
			for id := range m.state {
				ids = append(ids, id)
			}
			return []byte(strings.Join(ids, "\n")), nil
		case "inspect":
			c, ok := m.state[args[len(args)-1]]
			if !ok {
				return nil, errors.New("missing")
			}
			var ports []map[string]string
			if c.NativePort != "" {
				ports = []map[string]string{{"HostIP": "100.122.41.16", "HostPort": strings.TrimPrefix(c.NativePort, "100.122.41.16:")}}
			}
			var broadcastPorts, wikiPorts []map[string]string
			if c.Service == "wiki" {
				wikiPorts = ports
			} else {
				broadcastPorts = ports
			}
			return json.Marshal([]any{c.ID, c.Name, c.Image, c.State, c.Restarts, c.Started, c.Health, c.Project, c.Service, c.ImageRef, c.ConfigHash, broadcastPorts, wikiPorts})
		case "pull":
			if !quiet {
				m.t.Fatal("pull must be quiet")
			}
			m.pulled = true
			return nil, nil
		case "tag":
			m.tag = args[2]
			return nil, nil
		case "image":
			if args[1] == "ls" {
				if m.tag == "" {
					return nil, nil
				}
				return []byte(oldImage), nil
			}
			ref := args[len(args)-1]
			id := newImage
			var digests []string
			if ref == newImage {
				id = newImage
			} else if ref == m.tag || ref == oldImage {
				id = oldImage
			} else if ref == m.candidate {
				if !m.pulled {
					return nil, errors.New("not staged")
				}
				digests = []string{m.candidate}
			} else {
				return nil, errors.New("unknown image")
			}
			return json.Marshal([]any{id, "linux", runtime.GOARCH, digests, revision})
		}
	}
	return nil, fmt.Errorf("unexpected modeled operation %s", name)
}

func fixture(t *testing.T) (Engine, *mock, Target) { return siteFixture(t, "channel_boardcast") }
func siteFixture(t *testing.T, service string) (Engine, *mock, Target) {
	t.Helper()
	root := t.TempDir()
	for p, b := range map[string]string{"compose/b1.yml": "test", "scripts/vps-compose": "VPSCTL_HOST_LOCK_PROTOCOL_V1", "configs/b1/env-files.txt": "configs/b1/test.env\n", "configs/b1/test.env": "SYNTHETIC=placeholder\n", "configs/b1/broadcastchannel/runtime.env": "PUBLIC_NAME=test\n"} {
		file := filepath.Join(root, p)
		if err := os.MkdirAll(filepath.Dir(file), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(file, []byte(b), 0600); err != nil {
			t.Fatal(err)
		}
	}
	target, err := FindTarget("b1", service)
	if err != nil {
		t.Fatal(err)
	}
	profile, _ := staticProfile(target)
	m := &mock{t: t, root: root, service: service, targetID: oldID, candidate: target.Repository + "@" + newImage, original: target.Repository + ":main", state: map[string]Container{}}
	m.state[oldID] = Container{ID: oldID, Name: "/vps-" + service + "-1", Image: oldImage, State: "running", Project: "vps", Service: target.Service, Started: "old", ImageRef: m.original, ConfigHash: oldHash, NativePort: "100.122.41.16:" + profile.published}
	m.state[siblingID] = Container{ID: siblingID, Name: "/vps-redis-1", Image: oldImage, State: "running", Project: "vps", Service: "redis", Started: "old"}
	e := Engine{Root: root, Runner: m, HostName: func() (string, error) { return "b1", nil }, HostAddress: func(host string) (bool, error) { return host == "b1", nil }, Disk: func(path string) (uint64, uint64, error) {
		if path != "/var/lib/docker" {
			t.Fatal("not Docker storage")
		}
		return 40 << 30, 20 << 30, nil
	}, Lock: func(string) (func(), error) { return func() {}, nil }, StateDir: filepath.Join(root, "state"), OpPath: func() (string, error) { return "/fake/op", nil }, Wait: func(context.Context, time.Duration) error { return nil }}
	return e, m, target
}
func TestPlanRejectsTyposAndInjections(t *testing.T) {
	_, _, target := fixture(t)
	for _, s := range []string{target.Repository + ":latest", "wrong@" + newImage, target.Repository + "@" + newImage + ";rm", target.Repository + "@sha256:aaaa"} {
		if _, err := Plan(target, s, oldImage, 1<<30); err == nil {
			t.Fatal("accepted invalid ref")
		}
	}
	for _, key := range [][2]string{{"b1", "oneap1"}, {"b1;echo", target.Service}} {
		if _, err := FindTarget(key[0], key[1]); err == nil {
			t.Fatal("invalid target accepted")
		}
	}
	if _, err := Plan(target, target.Repository+"@"+newImage, "latest", 1); err == nil {
		t.Fatal("missing baseline accepted")
	}
	if _, err := Plan(target, target.Repository+"@"+newImage, oldImage, 0); err == nil {
		t.Fatal("missing budget accepted")
	}
	for _, key := range [][2]string{{"b1", "oneapi"}, {"b1", "accounting"}, {"home", "metube"}, {"b1", "postgre"}, {"home", "go-ramjet"}} {
		v, err := FindTarget(key[0], key[1])
		if err != nil {
			t.Fatal(err)
		}
		p, err := Plan(v, v.Repository+"@"+newImage, oldImage, 1)
		if err != nil || p.ApplySupported {
			t.Fatal("unqualified workflow promoted")
		}
	}
}
func TestReleaseSuccessAndRollback(t *testing.T) {
	for _, failure := range []string{"", "native", "recreate", "sibling"} {
		t.Run(failure, func(t *testing.T) {
			e, m, target := fixture(t)
			m.failure = failure
			p, err := Plan(target, m.candidate, oldImage, 1<<30, revision)
			if err != nil {
				t.Fatal(err)
			}
			probe := func(_ context.Context, url string) error {
				if url != broadcastNative && url != broadcastPublic {
					t.Fatal("unexpected probe")
				}
				if m.failure == "native" && m.targetID == newID {
					return errors.New("candidate failed")
				}
				return nil
			}
			res, err := e.Release(context.Background(), p, probe)
			if failure == "" {
				if err != nil || !res.Accepted || m.targetID != newID || res.Previous != oldImage || res.RecoveryPending || e.noRecovery("b1") != nil {
					t.Fatalf("unexpected %+v %v", res, err)
				}
			} else {
				if err == nil || !res.RolledBack || m.targetID != restoredID || res.Accepted || !res.RecoveryPending || e.noRecovery("b1") == nil {
					t.Fatalf("expected guarded rollback: %+v %v", res, err)
				}
				r, err := e.recovery(target)
				if err != nil || r.Phase != "rolled_back" {
					t.Fatalf("missing rollback record: %+v %v", r, err)
				}
			}
			if pin, err := e.loadPin(target, res.RollbackRef); err != nil || pin.ConfigID != oldImage {
				t.Fatalf("missing pin: %+v %v", pin, err)
			}
			for _, c := range m.commands {
				j := strings.Join(c, " ")
				if strings.Contains(j, "--remove-orphans") || strings.Contains(j, " prune ") || strings.Contains(j, " down ") {
					t.Fatal("unsafe command")
				}
			}
		})
	}
}
func TestPreflightRefusesBeforeMutation(t *testing.T) {
	for _, failure := range []string{"host", "disk", "old", "probe", "forged_profile", "source", "canonical-pin", "prior-hash"} {
		t.Run(failure, func(t *testing.T) {
			e, m, target := fixture(t)
			p, _ := Plan(target, m.candidate, oldImage, 1<<30, revision)
			switch failure {
			case "host":
				e.HostName = func() (string, error) { return "home", nil }
			case "disk":
				e.Disk = func(string) (uint64, uint64, error) { return 40 << 30, 8 << 30, nil }
			case "old":
				p.ExpectedCurrent = newImage
			case "forged_profile":
				p.Target.Repository = "other"
			case "source":
				p.ExpectedSource = strings.Repeat("5", 40)
			case "canonical-pin":
				m.candidate = m.original
			case "prior-hash":
				c := m.state[oldID]
				c.ConfigHash = newHash
				m.state[oldID] = c
			}
			probe := func(context.Context, string) error {
				if failure == "probe" {
					return errors.New("bad health")
				}
				return nil
			}
			if _, err := e.Release(context.Background(), p, probe); err == nil {
				t.Fatal("bad preflight accepted")
			}
			for _, c := range m.commands {
				j := strings.Join(c, " ")
				if strings.Contains(j, " pull ") || strings.Contains(j, " up ") || strings.Contains(j, " tag ") {
					t.Fatal("mutated after refusal")
				}
			}
		})
	}
}
func TestQuietRunnerDoesNotReturnOutput(t *testing.T) {
	b, err := (ExecRunner{Dir: t.TempDir()}).Run(context.Background(), true, "printf", "synthetic-secret")
	if err != nil || len(b) != 0 {
		t.Fatal("quiet returned output")
	}
}
func TestSharedLock(t *testing.T) {
	path := filepath.Join(t.TempDir(), "host.lock")
	unlock, err := lockPath(path)
	if err != nil {
		t.Fatal(err)
	}
	if other, err := lockPath(path); err == nil {
		other()
		t.Fatal("double lock")
	}
	unlock()
	other, err := lockPath(path)
	if err != nil {
		t.Fatal(err)
	}
	other()
}

func TestWikiReleaseAndExplicitRollback(t *testing.T) {
	e, m, target := siteFixture(t, "wiki")
	p, err := Plan(target, m.candidate, oldImage, 1<<30, revision)
	if err != nil || !p.ApplySupported {
		t.Fatal("wiki must use typed site contract")
	}
	seen := map[string]bool{}
	probe := func(_ context.Context, url string) error {
		if url != wikiNative && url != wikiPublic {
			t.Fatal("wrong wiki probe")
		}
		seen[url] = true
		return nil
	}
	result, err := e.Release(context.Background(), p, probe)
	if err != nil || !result.Accepted || !seen[wikiNative] || !seen[wikiPublic] {
		t.Fatalf("wiki release: %+v %v", result, err)
	}
	rb, err := PlanRollback(target, result.RollbackRef, newImage, revision)
	if err != nil {
		t.Fatal(err)
	}
	result, err = e.Rollback(context.Background(), rb, probe)
	if err != nil || !result.RolledBack || !result.RecoveryPending {
		t.Fatalf("wiki rollback: %+v %v", result, err)
	}
}

func TestHealthAndStorage(t *testing.T) {
	e, m, target := siteFixture(t, "wiki")
	reports, err := e.Health(context.Background(), target.Host, target.Service, func(_ context.Context, url string) error { return nil })
	if err != nil || len(reports) != 1 || reports[0].Application != "native and public verified" || !reports[0].RuntimeReady {
		t.Fatalf("health: %+v %v", reports, err)
	}
	reports, err = e.Health(context.Background(), target.Host, target.Service, func(_ context.Context, url string) error {
		if url == wikiPublic {
			return errors.New("public unavailable")
		}
		return nil
	})
	if err == nil || reports[0].Application != "failed" {
		t.Fatal("failed public probe accepted")
	}
	report, err := e.Storage(context.Background(), target.Host, 1<<30)
	if err != nil || !report.Sufficient || report.DockerRoot != "/var/lib/docker" {
		t.Fatalf("storage: %+v %v", report, err)
	}
	report, err = e.Storage(context.Background(), target.Host, 20<<30)
	if err == nil || report.Sufficient {
		t.Fatal("insufficient capacity accepted")
	}
	for _, c := range m.commands {
		for _, arg := range c {
			if arg == "pull" || arg == "up" || arg == "tag" {
				t.Fatal("health/storage mutated")
			}
		}
	}
}

func TestRuntimeEvidenceIsReadOnlyAndChecksSourceAndSiblings(t *testing.T) {
	e, m, target := siteFixture(t, "wiki")
	ctx := context.Background()
	before, err := e.Capture(ctx, target.Host, revision)
	if err != nil {
		t.Fatal(err)
	}
	// Simulate an already-completed external release. The verification method
	// must not stage, recreate, pin, change data, or execute a shell.
	old := m.state[oldID]
	delete(m.state, oldID)
	old.ID = newID
	old.Image = newImage
	old.ImageRef = m.candidate
	old.ConfigHash = newHash
	m.state[newID] = old
	m.targetID = newID
	m.pulled = true
	probe := func(context.Context, string) error { return nil }
	report, err := e.VerifyRuntime(ctx, target, before, oldImage, revision, m.candidate, revision, probe)
	if err != nil || !report.RuntimeVerified || !report.SiblingsUnchanged || !report.ImmutableRuntimeReference || report.ImageSource != revision || report.Application != "native and public verified" {
		t.Fatalf("runtime evidence: %+v %v", report, err)
	}
	if _, err = e.VerifyRuntime(ctx, target, before, oldImage, revision, m.candidate, strings.Repeat("6", 40), probe); err == nil {
		t.Fatal("unexpected OCI source accepted")
	}
	sibling := m.state[siblingID]
	sibling.Restarts++
	m.state[siblingID] = sibling
	report, err = e.VerifyRuntime(ctx, target, before, oldImage, revision, m.candidate, revision, probe)
	if err == nil || report.SiblingsUnchanged || report.RuntimeVerified {
		t.Fatal("sibling drift accepted")
	}
	for _, argv := range m.commands {
		for _, arg := range argv {
			if arg == "pull" || arg == "up" || arg == "tag" {
				t.Fatal("verification mutated")
			}
		}
	}
}
func TestSnapshotStrictRead(t *testing.T) {
	e, _, target := fixture(t)
	s, err := e.Capture(context.Background(), target.Host, revision)
	if err != nil {
		t.Fatal(err)
	}
	raw, err := json.Marshal(s)
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(t.TempDir(), "baseline.json")
	if err = os.WriteFile(path, raw, 0600); err != nil {
		t.Fatal(err)
	}
	got, err := ReadSnapshot(path)
	if err != nil || got.Source != s.Source || len(got.Containers) != 2 {
		t.Fatal("valid snapshot refused")
	}
	if err = os.WriteFile(path, append(raw, []byte("{}")...), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err = ReadSnapshot(path); err == nil {
		t.Fatal("trailing input accepted")
	}
	alias := path + ".alias"
	if err = os.Symlink(path, alias); err != nil {
		t.Fatal(err)
	}
	if _, err = ReadSnapshot(alias); err == nil {
		t.Fatal("symlink accepted")
	}
}

func TestInspectTemplateSupportsMissingDockerHealthLabelsPorts(t *testing.T) {
	// Docker CLI uses missingkey=error; containers without configured
	// healthchecks omit State.Health entirely.
	tmpl, err := template.New("docker").Option("missingkey=error").Funcs(template.FuncMap{"json": func(v any) string { raw, _ := json.Marshal(v); return string(raw) }}).Parse(inspectFormat)
	if err != nil {
		t.Fatal(err)
	}
	obj := map[string]any{"Id": oldID, "Name": "/fixture", "Image": oldImage, "RestartCount": 0, "State": map[string]any{"Status": "running", "StartedAt": "old"}, "Config": map[string]any{"Image": "test:fixture"}, "NetworkSettings": map[string]any{}}
	var out bytes.Buffer
	if err = tmpl.Execute(&out, obj); err != nil {
		t.Fatal(err)
	}
	var fields []json.RawMessage
	if json.Unmarshal(out.Bytes(), &fields) != nil || len(fields) != 13 {
		t.Fatal("invalid selected inspect projection")
	}
}

func TestAccountingReadinessContract(t *testing.T) {
	for _, tc := range []struct {
		body string
		ok   bool
	}{
		{`{"status":"ok","checks":{"database":"ok"}}`, true},
		{`{"status":"ok","checks":{"database":"failed"}}`, false},
		{`{"status":"ok","database":"ok"}`, false},
		{`{"status":"unavailable","checks":{"database":"ok"}}`, false},
	} {
		res := &http.Response{StatusCode: 200, Header: http.Header{"Content-Type": {"application/json"}}, Body: io.NopCloser(strings.NewReader(tc.body))}
		if got := checkProbeResponse(accountingNative, res) == nil; got != tc.ok {
			t.Fatal("Accounting readiness contract mismatch")
		}
	}
}

func TestExactOperationalHostAddressAndDaemon(t *testing.T) {
	for host, ip := range map[string]string{"b1": "100.122.41.16", "home": "100.69.166.78", "dev": "100.75.198.70", "fs": "100.66.87.128"} {
		if hostAddress(host) != ip {
			t.Fatal("canonical bind identity differs")
		}
	}
	if hostAddress("wrong") != "" {
		t.Fatal("unknown host accepted")
	}
	for _, pair := range [][2]string{{"b1.laisky.com", "b1"}, {"home2", "home2"}, {"dev", "dev"}, {"server.example.com", "server.example.com"}} {
		if !sameDaemonHost(pair[0], pair[1]) {
			t.Fatal("same daemon host refused")
		}
	}
	for _, pair := range [][2]string{{"b1", "home2"}, {"b1.laisky.com", "b1.other.example"}, {"", ""}, {"dev", "home"}} {
		if sameDaemonHost(pair[0], pair[1]) {
			t.Fatal("mismatched daemon accepted")
		}
	}
}

func TestPlanFileRevalidatesDerivedFieldsAndTarget(t *testing.T) {
	_, m, target := fixture(t)
	p, err := Plan(target, m.candidate, oldImage, 1<<30, revision)
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(t.TempDir(), "release.json")
	write := func(p ReleasePlan) {
		raw, err := json.Marshal(p)
		if err != nil {
			t.Fatal(err)
		}
		if err = os.WriteFile(path, raw, 0600); err != nil {
			t.Fatal(err)
		}
	}
	p.ApplySupported = false
	p.Workflow = "untrusted"
	p.Steps = []string{"arbitrary instructions"}
	write(p)
	got, err := ReadPlan(path, false)
	if err != nil || !got.ApplySupported || got.Workflow == "untrusted" || got.Steps[0] == "arbitrary instructions" {
		t.Fatal("plan derived fields not recomputed")
	}
	if _, err = ReadPlan(path, true); err == nil {
		t.Fatal("release plan accepted for rollback")
	}
	p.Target.Repository = "other"
	write(p)
	if _, err = ReadPlan(path, false); err == nil {
		t.Fatal("forged plan target accepted")
	}
}

func TestDormantObservedServiceIsNotAnOutage(t *testing.T) {
	e, m, _ := fixture(t)
	if err := os.WriteFile(filepath.Join(e.Root, "compose/home.yml"), []byte("test"), 0600); err != nil {
		t.Fatal(err)
	}
	e.HostAddress = func(host string) (bool, error) { return host == "home", nil }
	c := m.state[oldID]
	c.Service = "victoria-logs"
	c.State = "exited"
	m.state[oldID] = c
	r, err := e.Health(context.Background(), "home", "victoria-logs", func(context.Context, string) error { t.Fatal("dormant probed"); return nil })
	if err != nil || len(r) != 1 || !r[0].Dormant || r[0].Application != "inactive by design" {
		t.Fatalf("dormant expected state: %+v %v", r, err)
	}
	c.State = "running"
	m.state[oldID] = c
	if _, err = e.Health(context.Background(), "home", "victoria-logs", func(context.Context, string) error { return nil }); err == nil {
		t.Fatal("unexpected running dormant service accepted")
	}
}
