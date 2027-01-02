package ops

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"os/user"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"syscall"
	"time"
)

type Target struct {
	Host       string `json:"host"`
	Service    string `json:"service"`
	Repository string `json:"repository"`
	Profile    string `json:"profile"`
	Probe      string `json:"probe,omitempty"`
}

func (t Target) Key() string { return t.Host + "/" + t.Service }

// Only canonical operational services belong here. A non-image profile is
// intentionally not eligible for a generic image replacement.
var Targets = []Target{
	{"b1", "accounting", "ghcr.io/laisky/accounting", "database-migrating", accountingNative},
	{"b1", "derper", "ppcelery/derper", "specialized", ""},
	{"b1", "trojan-go", "ppcelery/trojan-go", "specialized", ""},
	{"b1", "glider", "ppcelery/glider", "specialized", ""},
	{"b1", "glider-sg", "ppcelery/glider", "specialized", ""},
	{"b1", "glider-isp", "ppcelery/glider", "specialized", ""},
	{"b1", "haproxy", "haproxy", "specialized", ""},
	{"b1", "glider-warp", "ppcelery/glider", "specialized", ""},
	{"b1", "mongodb6", "mongo", "database", ""},
	{"b1", "dns", "axeleroy/dnsproxy", "specialized", ""},
	{"b1", "doh", "satishweb/doh-server", "specialized", ""},
	{"b1", "oneapi", "ppcelery/one-api", "application-workflow", oneAPINative},
	{"b1", "swag", "lscr.io/linuxserver/swag", "specialized", ""},
	{"b1", "graphql", "ppcelery/laisky-blog-graphql", "application-workflow", ""},
	{"b1", "nginx", "nginx", "specialized", ""},
	{"b1", "ingress-collector", "otel/opentelemetry-collector-contrib", "specialized", ""},
	{"b1", "pccs", "ppcelery/pccs", "specialized", ""},
	{"b1", "blog-v2", "ppcelery/laisky-blog-v2", "application-workflow", ""},
	{"b1", "go-ramjet", "ppcelery/go-ramjet", "worker-workflow", ""},
	{"b1", "wiki", "ppcelery/wiki", "stateless-pinned", wikiNative},
	{"b1", "hysteria", "tobyxdd/hysteria", "specialized", ""},
	{"b1", "proxy_bbt", "ppcelery/tinyproxy", "specialized", ""},
	{"b1", "channel_boardcast", "ghcr.io/miantiao-me/broadcastchannel", "stateless-pinned", "http://100.122.41.16:14321/"},
	{"b1", "postgre", "ppcelery/postgres", "database", ""},
	{"b1", "redis", "redis", "database", ""},
	{"home", "go-ramjet", "ppcelery/go-ramjet", "worker-workflow", ""},
	{"home", "ramjet", "ppcelery/ramjet", "worker-workflow", ""},
	{"home", "minio", "pgsty/minio", "storage", ""},
	{"home", "glider", "ppcelery/glider", "specialized", ""},
	{"home", "glider-gfw", "ppcelery/glider", "specialized", ""},
	{"home", "monitor", "prom/node-exporter", "specialized", ""},
	{"home", "pdf", "frooodle/s-pdf", "application-workflow", ""},
	{"home", "metube", "ghcr.io/laisky/metube", "tenant-workflow", metubeNative},
	{"home", "greptime", "greptime/greptimedb", "database", ""},
	{"home", "otel-collector", "otel/opentelemetry-collector-contrib", "specialized", ""},
	{"home", "victoria-metrics", "victoriametrics/victoria-metrics", "dormant", ""},
	{"home", "victoria-logs", "victoriametrics/victoria-logs", "dormant", ""},
	{"home", "victoria-traces", "victoriametrics/victoria-traces", "dormant", ""},
	{"home", "grafana", "grafana/grafana", "dormant", ""},
	{"home", "observability-gateway", "otel/opentelemetry-collector-contrib", "specialized", ""},
	{"home", "observability-victoria-metrics", "victoriametrics/victoria-metrics", "database", ""},
	{"home", "observability-victoria-logs", "victoriametrics/victoria-logs", "database", ""},
	{"home", "observability-victoria-traces", "victoriametrics/victoria-traces", "database", ""},
	{"home", "observability-grafana", "grafana/grafana", "specialized", ""},
	{"fs", "minio", "pgsty/minio", "storage", ""},
	{"fs", "nginx", "nginx", "specialized", ""},
	{"dev", "postgre", "ppcelery/postgres", "database", ""},
	{"dev", "postgres", "postgres", "database", ""},
	{"dev", "artex", "artex-local", "dormant", ""},
}

func ValidHost(s string) bool {
	switch s {
	case "b1", "home", "fs", "dev":
		return true
	}
	return false
}
func FindTarget(host, service string) (Target, error) {
	for _, t := range Targets {
		if t.Host == host && t.Service == service {
			return t, nil
		}
	}
	return Target{}, errors.New("unknown host/service; use list")
}

var digestRE = regexp.MustCompile(`^sha256:[a-f0-9]{64}$`)

func IsDigest(s string) bool { return digestRE.MatchString(s) }
func ValidateImage(t Target, image string) error {
	if t.Profile == "dormant" {
		return errors.New("dormant service is not a release target")
	}
	if !strings.HasPrefix(image, t.Repository+"@") || !IsDigest(strings.TrimPrefix(image, t.Repository+"@")) {
		return errors.New("image must be the configured repository plus an immutable sha256 digest")
	}
	return nil
}

// Run only controlled argument vectors. Secret-bearing commands are quiet,
// errors contain no subprocess output, and parsing collects only explicitly
// selected nonsecret transport fields. Never use a shell or generic passthrough.
type Runner interface {
	Run(ctx context.Context, quiet bool, name string, args ...string) ([]byte, error)
}
type ExecRunner struct{ Dir string }
type boundedBuffer struct {
	b        []byte
	limit    int
	overflow bool
}

func (b *boundedBuffer) Write(p []byte) (int, error) {
	n := len(p)
	remain := b.limit - len(b.b)
	if remain < len(p) {
		b.overflow = true
		p = p[:max(0, remain)]
	}
	b.b = append(b.b, p...)
	return n, nil
}
func (r ExecRunner) command(ctx context.Context, name string, args ...string) *exec.Cmd {
	if name == "docker" {
		args = append([]string{"--host", localDocker}, args...)
	}
	cmd := exec.CommandContext(ctx, name, args...)
	cmd.Env = localCommandEnv(os.Environ())
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	cmd.Cancel = func() error {
		err := syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL)
		if errors.Is(err, syscall.ESRCH) {
			return os.ErrProcessDone
		}
		return err
	}
	cmd.WaitDelay = 5 * time.Second
	cmd.Dir = r.Dir
	cmd.Stderr = io.Discard
	return cmd
}
func (r ExecRunner) Run(ctx context.Context, quiet bool, name string, args ...string) ([]byte, error) {
	cmd := r.command(ctx, name, args...)
	var b boundedBuffer
	b.limit = 2 << 20
	if quiet {
		cmd.Stdout = io.Discard
	} else {
		cmd.Stdout = &b
	}
	cmd.Stderr = io.Discard
	if err := cmd.Run(); err != nil {
		return nil, fmt.Errorf("%s failed (output suppressed): %w", filepath.Base(name), safeExecError(err))
	}
	if b.overflow {
		return nil, errors.New("bounded command output exceeded")
	}
	return b.b, nil
}
func safeExecError(err error) error {
	var e *exec.ExitError
	if errors.As(err, &e) {
		return fmt.Errorf("exit %d", e.ExitCode())
	}
	return errors.New("could not complete command")
}

type Container struct {
	ID         string `json:"id"`
	Name       string `json:"name"`
	Image      string `json:"image"`
	State      string `json:"state"`
	Restarts   int    `json:"restarts"`
	Started    string `json:"started"`
	Health     string `json:"health"`
	Project    string `json:"project"`
	Service    string `json:"service"`
	ImageRef   string `json:"image_ref"`
	ConfigHash string `json:"compose_config_hash"`
	NativePort string `json:"native_port,omitempty"`
}

const inspectFormat = `[{{json .Id}},{{json .Name}},{{json .Image}},{{json .State.Status}},{{json .RestartCount}},{{json .State.StartedAt}},{{with index .State "Health"}}{{json (index . "Status")}}{{else}}""{{end}},{{with index .Config "Labels"}}{{json (index . "com.docker.compose.project")}}{{else}}""{{end}},{{with index .Config "Labels"}}{{json (index . "com.docker.compose.service")}}{{else}}""{{end}},{{json .Config.Image}},{{with index .Config "Labels"}}{{json (index . "com.docker.compose.config-hash")}}{{else}}""{{end}},{{with index .NetworkSettings "Ports"}}{{json (index . "4321/tcp")}}{{else}}null{{end}},{{with index .NetworkSettings "Ports"}}{{json (index . "1313/tcp")}}{{else}}null{{end}}]`

type Engine struct {
	Root        string
	Runner      Runner
	HostName    func() (string, error)
	HostAddress func(string) (bool, error)
	Disk        func(string) (uint64, uint64, error)
	Lock        func(string) (func(), error)
	StateDir    string
	OpPath      func() (string, error)
	Wait        func(context.Context, time.Duration) error
}

func NewEngine(root string) Engine {
	home := ""
	if current, err := user.Current(); err == nil {
		home = current.HomeDir
	}
	stateDir := ""
	if filepath.IsAbs(home) {
		stateDir = filepath.Join(home, ".local/state/vpsctl")
	}
	return Engine{Root: root, Runner: ExecRunner{root}, HostName: os.Hostname, HostAddress: hasHostAddress, Disk: diskStat, Lock: Lock, StateDir: stateDir, OpPath: findOp, Wait: waitContext}
}
func (e Engine) checkHost(host string) error {
	if !ValidHost(host) {
		return errors.New("unknown host")
	}
	actual, err := e.HostName()
	if err != nil {
		return errors.New("cannot identify execution host")
	}
	addressOK, addressErr := e.HostAddress(host)
	if actual == "" || addressErr != nil || !addressOK {
		return errors.New("refusing operation on mismatched host; run on the named host")
	}
	for _, p := range []string{"compose/" + host + ".yml", "scripts/vps-compose"} {
		if st, err := os.Lstat(filepath.Join(e.Root, p)); err != nil || !st.Mode().IsRegular() {
			return errors.New("canonical checkout missing required source")
		}
	}
	return nil
}
func (e Engine) Snap(ctx context.Context) (map[string]Container, error) {
	ids, err := e.Runner.Run(ctx, false, "docker", "ps", "-aq", "--no-trunc")
	if err != nil {
		return nil, err
	}
	out := map[string]Container{}
	for _, id := range strings.Fields(string(ids)) {
		if !regexp.MustCompile(`^[0-9a-f]{64}$`).MatchString(id) {
			return nil, errors.New("unexpected docker ID")
		}
		raw, err := e.Runner.Run(ctx, false, "docker", "inspect", "--format", inspectFormat, id)
		if err != nil {
			return nil, err
		}
		var a []json.RawMessage
		if json.Unmarshal(raw, &a) != nil || len(a) != 13 {
			return nil, errors.New("invalid container status")
		}
		var c Container
		dest := []any{&c.ID, &c.Name, &c.Image, &c.State, &c.Restarts, &c.Started, &c.Health, &c.Project, &c.Service, &c.ImageRef, &c.ConfigHash}
		for i := range dest {
			if json.Unmarshal(a[i], dest[i]) != nil {
				return nil, errors.New("invalid selected container field")
			}
		}
		var bindings []struct {
			HostIP   string
			HostPort string
		}
		portIndex := 11
		if c.Service == "wiki" {
			portIndex = 12
		}
		if json.Unmarshal(a[portIndex], &bindings) != nil {
			return nil, errors.New("invalid selected port bindings")
		}
		if len(bindings) == 1 {
			c.NativePort = bindings[0].HostIP + ":" + bindings[0].HostPort
		}
		if c.ID != id || !IsDigest(c.Image) {
			return nil, errors.New("unverified identity or image")
		}
		out[c.ID] = c
	}
	return out, nil
}
func TargetContainer(s map[string]Container, t Target) (Container, error) {
	var result Container
	count := 0
	for _, c := range s {
		if c.Project == "vps" && c.Service == t.Service {
			result = c
			count++
		}
	}
	if count != 1 {
		return Container{}, errors.New("target must map to exactly one existing vps container")
	}
	return result, nil
}
func SiblingsUnchanged(before, after map[string]Container, oldID, newID string) bool {
	if oldID != newID {
		if _, exists := after[oldID]; exists {
			return false
		}
		if _, exists := before[newID]; exists {
			return false
		}
	}
	for id, c := range before {
		if id == oldID {
			continue
		}
		if a, ok := after[id]; !ok || a != c {
			return false
		}
	}
	for id := range after {
		if id == newID {
			continue
		}
		if _, ok := before[id]; !ok {
			return false
		}
	}
	return true
}
func (e Engine) Validate(ctx context.Context, host string, withSecrets bool) error {
	if !ValidHost(host) {
		return errors.New("unknown host")
	}
	if !withSecrets {
		_, err := e.Runner.Run(ctx, true, "docker", "compose", "-p", "vps", "--project-directory", e.Root, "-f", "compose/"+host+".yml", "config", "--no-interpolate", "--no-env-resolution", "--quiet")
		return err
	}
	if err := e.checkHost(host); err != nil {
		return err
	}
	if err := e.proveCanonical(ctx); err != nil {
		return err
	}
	if _, err := e.dockerStorage(ctx, host); err != nil {
		return err
	}
	_, err := e.vaultCompose(ctx, true, host, nil, "config", "--quiet")
	return err
}
func diskStat(path string) (uint64, uint64, error) {
	var s syscall.Statfs_t
	err := syscall.Statfs(path, &s)
	if err != nil {
		return 0, 0, err
	}
	return uint64(s.Blocks) * uint64(s.Bsize), uint64(s.Bavail) * uint64(s.Bsize), nil
}

const reserve = uint64(512 << 20)

func (e Engine) checkDisk(storage string, budget uint64) error {
	total, available, err := e.Disk(storage)
	if err != nil || total == 0 {
		return errors.New("disk capacity cannot be verified")
	}
	floor := (total + 4) / 5
	if available < floor || available-floor < reserve || budget > available-floor-reserve {
		return errors.New("insufficient disk headroom above 20% floor plus 512 MiB reserve")
	}
	return nil
}
func waitContext(ctx context.Context, d time.Duration) error {
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-time.After(d):
		return nil
	}
}
func (e Engine) Status(ctx context.Context, host, service string) ([]Container, error) {
	if err := e.checkHost(host); err != nil {
		return nil, err
	}
	if _, err := e.dockerStorage(ctx, host); err != nil {
		return nil, err
	}
	if service != "" {
		if _, err := FindTarget(host, service); err != nil {
			return nil, err
		}
	}
	snapshot, err := e.Snap(ctx)
	if err != nil {
		return nil, err
	}
	out := []Container{}
	for _, c := range snapshot {
		if c.Project == "vps" && (service == "" || c.Service == service) {
			out = append(out, c)
		}
	}
	if service != "" && len(out) != 1 {
		return nil, errors.New("target does not map to one existing container")
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Service < out[j].Service })
	return out, nil
}
