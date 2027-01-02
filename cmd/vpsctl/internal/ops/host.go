package ops

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"os/user"
	"path/filepath"
	"regexp"
	"runtime"
	"slices"
	"strings"
	"syscall"
	"time"
)

const localDocker = "unix:///var/run/docker.sock"
const broadcastNative = "http://100.122.41.16:14321/"
const broadcastPublic = "https://notes.laisky.com/"
const wikiNative = "http://100.122.41.16:21313/"
const wikiPublic = "https://wiki.laisky.com/"
const oneAPINative = "http://100.122.41.16:33000/api/status"
const oneAPIPublic = "https://oneapi.laisky.com/api/status"
const accountingNative = "http://127.0.0.1:18084/readyz"
const accountingPublic = "https://accounting.laisky.com/"
const metubeNative = "http://100.69.166.78:22081/auth/sign-in"

func localCommandEnv(src []string) []string {
	out := make([]string, 0, len(src)+1)
	for _, entry := range src {
		key, _, _ := strings.Cut(entry, "=")
		if strings.HasPrefix(key, "COMPOSE_") || strings.HasPrefix(key, "DOCKER_") && key != "DOCKER_CONFIG" ||
			key == "BASH_ENV" || key == "ENV" || key == "PYTHONPATH" || key == "PYTHONHOME" {
			continue
		}
		out = append(out, entry)
	}
	return append(out, "DOCKER_HOST="+localDocker)
}

// These addresses are already the canonical bind identities in compose/*.yml.
// Using the address instead of a provider's hostname also works on renamed
// machines and avoids adding private provider identifiers to repository source.
func hostAddress(host string) string {
	switch host {
	case "b1":
		return "100.122.41.16"
	case "home":
		return "100.69.166.78"
	case "dev":
		return "100.75.198.70"
	case "fs":
		return "100.66.87.128"
	default:
		return ""
	}
}
func hasHostAddress(host string) (bool, error) {
	expected := hostAddress(host)
	if expected == "" {
		return false, errors.New("unknown host")
	}
	addresses, err := net.InterfaceAddrs()
	if err != nil {
		return false, err
	}
	for _, addr := range addresses {
		ip, _, err := net.ParseCIDR(addr.String())
		if err == nil && ip.String() == expected {
			return true, nil
		}
	}
	return false, nil
}
func sameDaemonHost(osName, daemonName string) bool {
	if osName == "" || daemonName == "" {
		return false
	}
	if osName == daemonName {
		return true
	}
	// Some Docker installations use the short form of the OS hostname.
	return !strings.Contains(osName, ".") && strings.HasPrefix(daemonName, osName+".") ||
		!strings.Contains(daemonName, ".") && strings.HasPrefix(osName, daemonName+".")
}

func (e Engine) proveCanonical(ctx context.Context) error {
	actual, err := filepath.EvalSymlinks(e.Root)
	if err != nil || actual != e.Root {
		return errors.New("select exact canonical checkout root, not a symlink")
	}
	raw, err := e.Runner.Run(ctx, false, "git", "rev-parse", "--show-toplevel")
	if err != nil || strings.TrimSpace(string(raw)) != e.Root {
		return errors.New("checkout root not verified")
	}
	raw, err = e.Runner.Run(ctx, false, "git", "remote", "get-url", "origin")
	if err != nil {
		return errors.New("canonical origin unavailable")
	}
	switch strings.TrimSpace(string(raw)) {
	case "git@github.com:Laisky/VPS", "git@github.com:Laisky/VPS.git", "https://github.com/Laisky/VPS", "https://github.com/Laisky/VPS.git":
	default:
		return errors.New("checkout origin is not canonical VPS")
	}
	for _, args := range [][]string{{"diff", "--quiet", "--"}, {"diff", "--cached", "--quiet", "--"}} {
		if _, err := e.Runner.Run(ctx, true, "git", args...); err != nil {
			return errors.New("tracked canonical source must be clean")
		}
	}
	return nil
}

func (e Engine) sourceRevision(ctx context.Context) (string, error) {
	raw, err := e.Runner.Run(ctx, false, "git", "rev-parse", "HEAD")
	id := strings.TrimSpace(string(raw))
	if err != nil || !regexp.MustCompile(`^[a-f0-9]{40}$`).MatchString(id) {
		return "", errors.New("source revision not verified")
	}
	return id, nil
}

func (e Engine) dockerStorage(ctx context.Context, host string) (string, error) {
	raw, err := e.Runner.Run(ctx, false, "docker", "info", "--format", `[{{json .Name}},{{json .DockerRootDir}},{{json .OSType}}]`)
	if err != nil {
		return "", err
	}
	var a []string
	local, hostErr := e.HostName()
	verified, addressErr := e.HostAddress(host)
	if json.Unmarshal(raw, &a) != nil || len(a) != 3 || hostErr != nil || addressErr != nil || !verified || !sameDaemonHost(local, a[0]) || a[2] != "linux" || !filepath.IsAbs(a[1]) {
		return "", errors.New("local Docker daemon host or storage not verified")
	}
	return filepath.Clean(a[1]), nil
}

type ImageMeta struct {
	ID             string
	RepoDigests    []string
	SourceRevision string
}

func normalizeDigest(ref string) string {
	ref = strings.TrimPrefix(ref, "docker.io/")
	ref = strings.TrimPrefix(ref, "library/")
	return ref
}
func (e Engine) image(ctx context.Context, ref string) (ImageMeta, error) {
	raw, err := e.Runner.Run(ctx, false, "docker", "image", "inspect", "--format", `[{{json .Id}},{{json .Os}},{{json .Architecture}},{{json (index . "RepoDigests")}},{{with index .Config "Labels"}}{{json (index . "org.opencontainers.image.revision")}}{{else}}""{{end}}]`, ref)
	if err != nil {
		return ImageMeta{}, err
	}
	var a []json.RawMessage
	if json.Unmarshal(raw, &a) != nil || len(a) != 5 {
		return ImageMeta{}, errors.New("invalid image metadata")
	}
	var id, osName, arch, source string
	var digests []string
	if json.Unmarshal(a[0], &id) != nil || json.Unmarshal(a[1], &osName) != nil || json.Unmarshal(a[2], &arch) != nil || json.Unmarshal(a[3], &digests) != nil || json.Unmarshal(a[4], &source) != nil ||
		!IsDigest(id) || osName != "linux" || arch != runtime.GOARCH {
		return ImageMeta{}, errors.New("unverified image or architecture")
	}
	if strings.Contains(ref, "@") && !slices.ContainsFunc(digests, func(d string) bool { return normalizeDigest(d) == normalizeDigest(ref) }) {
		return ImageMeta{}, errors.New("image does not contain exact requested registry digest")
	}
	return ImageMeta{ID: id, RepoDigests: digests, SourceRevision: source}, nil
}

func (e Engine) stageLocked(ctx context.Context, t Target, ref string, budget uint64) (string, error) {
	if err := ValidateImage(t, ref); err != nil {
		return "", err
	}
	if budget == 0 {
		return "", errors.New("verified uncompressed image allocation budget required")
	}
	storage, err := e.dockerStorage(ctx, t.Host)
	if err != nil {
		return "", err
	}
	// Avoid a pull and budget reservation when the immutable candidate is already present.
	if meta, err := e.image(ctx, ref); err == nil {
		if err = e.checkDisk(storage, 0); err != nil {
			return "", err
		}
		return meta.ID, nil
	}
	if err = e.checkDisk(storage, budget); err != nil {
		return "", err
	}
	if _, err = e.Runner.Run(ctx, true, "docker", "pull", ref); err != nil {
		return "", err
	}
	afterStorage, err := e.dockerStorage(ctx, t.Host)
	if err != nil || afterStorage != storage {
		return "", errors.New("Docker storage changed during staging")
	}
	if err = e.checkDisk(storage, 0); err != nil {
		return "", err
	}
	meta, err := e.image(ctx, ref)
	return meta.ID, err
}
func (e Engine) Stage(ctx context.Context, t Target, ref string, budget uint64, apply bool) (string, error) {
	canonical, err := FindTarget(t.Host, t.Service)
	if err != nil || canonical != t {
		return "", errors.New("target profile mismatch")
	}
	if err = ValidateImage(t, ref); err != nil {
		return "", err
	}
	if !apply {
		return "", nil
	}
	if err = e.checkHost(t.Host); err != nil {
		return "", err
	}
	if err = e.proveCanonical(ctx); err != nil {
		return "", err
	}
	unlock, err := e.Lock(t.Host)
	if err != nil {
		return "", err
	}
	defer unlock()
	if err = e.noRecovery(t.Host); err != nil {
		return "", err
	}
	before, err := e.Snap(ctx)
	if err != nil {
		return "", err
	}
	id, err := e.stageLocked(ctx, t, ref, budget)
	if err != nil {
		return "", err
	}
	after, err := e.Snap(ctx)
	if err != nil || !SiblingsUnchanged(before, after, "", "") {
		return "", errors.New("container state changed during stage; investigate independently")
	}
	return id, nil
}

func Lock(host string) (func(), error) {
	if !ValidHost(host) {
		return nil, errors.New("unknown host")
	}
	return lockPath(filepath.Join("/run/lock", "laisky-vps-"+host+".lock"))
}
func lockPath(path string) (func(), error) {
	fd, err := syscall.Open(path, syscall.O_CREAT|syscall.O_RDWR|syscall.O_NOFOLLOW|syscall.O_CLOEXEC, 0600)
	if err != nil {
		return nil, errors.New("cannot obtain canonical host lock")
	}
	f := os.NewFile(uintptr(fd), path)
	st, err := f.Stat()
	if err != nil || !st.Mode().IsRegular() || st.Mode().Perm() != 0600 || st.Sys().(*syscall.Stat_t).Uid != uint32(os.Getuid()) {
		f.Close()
		return nil, errors.New("canonical host lock ownership or mode invalid")
	}
	if err = syscall.Flock(fd, syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		f.Close()
		return nil, errors.New("another operation holds the host lock")
	}
	return func() { _ = syscall.Flock(fd, syscall.LOCK_UN); _ = f.Close() }, nil
}

var manifestPathRE = regexp.MustCompile(`^[a-zA-Z0-9._/-]+$`)

func vaultReferences(root, host string) ([]string, error) {
	if !ValidHost(host) {
		return nil, errors.New("unknown host")
	}
	manifest := filepath.Join(root, "configs", host, "env-files.txt")
	st, err := os.Lstat(manifest)
	if err != nil || !st.Mode().IsRegular() || st.Size() > 64<<10 {
		return nil, errors.New("invalid host reference manifest")
	}
	f, err := os.Open(manifest)
	if err != nil {
		return nil, errors.New("cannot open host reference manifest")
	}
	defer f.Close()
	var refs []string
	seen := map[string]bool{}
	scan := bufio.NewScanner(f)
	for scan.Scan() {
		line := scan.Text()
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		if !manifestPathRE.MatchString(line) || filepath.IsAbs(line) || filepath.Clean(line) != line || line == "." || strings.HasPrefix(line, "../") || seen[line] || len(refs) >= 128 {
			return nil, errors.New("invalid host reference path")
		}
		full := filepath.Join(root, line)
		actual, err := filepath.EvalSymlinks(full)
		st, stErr := os.Lstat(full)
		if err != nil || actual != full || stErr != nil || !st.Mode().IsRegular() {
			return nil, errors.New("invalid host reference file")
		}
		refs = append(refs, "--env-file=./"+line)
		seen[line] = true
	}
	if scan.Err() != nil || len(refs) == 0 {
		return nil, errors.New("empty or unreadable host reference manifest")
	}
	return refs, nil
}
func findOp() (string, error) {
	var path string
	if current, err := user.Current(); err == nil && filepath.IsAbs(current.HomeDir) {
		candidate := filepath.Join(current.HomeDir, ".local/bin/op")
		if st, err := os.Stat(candidate); err == nil && st.Mode().IsRegular() && st.Mode().Perm()&0100 != 0 {
			path = candidate
		}
	}
	if path == "" {
		var err error
		path, err = exec.LookPath("op")
		if err != nil {
			return "", errors.New("1Password CLI unavailable")
		}
	}
	resolved, err := filepath.EvalSymlinks(path)
	if err != nil || !filepath.IsAbs(resolved) {
		return "", errors.New("1Password CLI path not verified")
	}
	st, err := os.Stat(resolved)
	if err != nil || !st.Mode().IsRegular() || st.Mode().Perm()&0111 == 0 || st.Mode().Perm()&0022 != 0 {
		return "", errors.New("1Password CLI executable mode not verified")
	}
	return resolved, nil
}

func (e Engine) vaultCompose(ctx context.Context, quiet bool, host string, overlays []string, tail ...string) ([]byte, error) {
	refs, err := vaultReferences(e.Root, host)
	if err != nil {
		return nil, err
	}
	op, err := e.OpPath()
	if err != nil {
		return nil, err
	}
	args := append([]string{"run"}, refs...)
	args = append(args, "--", "./scripts/vault-compose-env.py", "docker", "--host", localDocker, "compose", "-p", "vps", "--project-directory", e.Root, "-f", "compose/"+host+".yml")
	for _, overlay := range overlays {
		args = append(args, "-f", overlay)
	}
	return e.Runner.Run(ctx, quiet, op, append(args, tail...)...)
}

const minioHomeReady = "http://100.69.166.78:19000/minio/health/ready"
const minioFSReady = "http://100.66.87.128:19000/minio/health/ready"

func Probe(ctx context.Context, url string) error {
	switch url {
	case broadcastNative, broadcastPublic, wikiNative, wikiPublic, oneAPINative, oneAPIPublic, accountingNative, accountingPublic, metubeNative, metubePublic, pythonRamjetHealth, minioHomeReady, minioFSReady:
	default:
		return errors.New("unqualified native probe")
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return errors.New("invalid configured probe")
	}
	req.Header.Set("User-Agent", "vpsctl/1.0")
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil
	defer transport.CloseIdleConnections()
	c := http.Client{Transport: transport, Timeout: 5 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	res, err := c.Do(req)
	if err != nil {
		return errors.New("native probe unreachable")
	}
	defer res.Body.Close()
	return checkProbeResponse(url, res)
}

func checkProbeResponse(url string, res *http.Response) error {
	if res.StatusCode != 200 {
		return fmt.Errorf("native probe HTTP %d", res.StatusCode)
	}
	if url == minioHomeReady || url == minioFSReady {
		return nil
	}
	if url == pythonRamjetHealth {
		body, err := io.ReadAll(io.LimitReader(res.Body, 65))
		if err != nil || len(body) > 64 || strings.TrimSpace(string(body)) != "hello, world" {
			return errors.New("native Python Ramjet health marker not verified")
		}
		return nil
	}
	if url == oneAPINative || url == oneAPIPublic {
		var body struct {
			Success bool `json:"success"`
		}
		if json.NewDecoder(io.LimitReader(res.Body, 256<<10)).Decode(&body) != nil || !body.Success {
			return errors.New("native API status did not report success")
		}
		return nil
	}
	if url == accountingNative {
		var body struct {
			Status string `json:"status"`
			Checks struct {
				Database string `json:"database"`
			} `json:"checks"`
		}
		if json.NewDecoder(io.LimitReader(res.Body, 32<<10)).Decode(&body) != nil || body.Status != "ok" || body.Checks.Database != "ok" {
			return errors.New("Accounting database readiness not verified")
		}
		return nil
	}
	marker := "laiskynotes"
	switch url {
	case wikiNative, wikiPublic:
		marker = "Laisky Wiki | Wiki"
	case accountingPublic:
		marker = "Accounting"
	case metubeNative, metubePublic:
		marker = "<html"
	}
	body, err := io.ReadAll(io.LimitReader(res.Body, (512<<10)+1))
	if err != nil || len(body) > 512<<10 || !strings.Contains(res.Header.Get("Content-Type"), "text/html") || !strings.Contains(string(body), marker) {
		return errors.New("qualified public-page marker not verified")
	}
	return nil
}
