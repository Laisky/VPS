package ops

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/netip"
	"strings"
	"time"
)

func isGoRamjet(t Target) bool {
	return (t.Host == "b1" || t.Host == "home") && t.Service == "go-ramjet" && t.Profile == "worker-workflow"
}

const workerReadinessFormat = `[{{json .State.ExitCode}},{{json .HostConfig.Init}},{{with index .NetworkSettings.Networks "vps_default"}}{{json (index . "IPAddress")}}{{else}}""{{end}}]`

func verifyRamjetVersion(ctx context.Context, client *http.Client, ip netip.Addr) error {
	if !ip.Is4() || !ip.IsPrivate() {
		return errors.New("worker direct address not private IPv4")
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, "http://"+ip.String()+":24456/gptchat/version", nil)
	if err != nil {
		return errors.New("invalid fixed worker probe")
	}
	response, err := client.Do(req)
	if err != nil {
		return errors.New("worker version readiness unavailable")
	}
	defer response.Body.Close()
	data, err := io.ReadAll(io.LimitReader(response.Body, (1<<20)+1))
	if err != nil || len(data) > 1<<20 || response.StatusCode != 200 || !json.Valid(data) {
		return errors.New("worker version readiness contract failed")
	}
	return nil
}
func (e Engine) probeRamjet(ctx context.Context, c Container) error {
	if !healthy(c) || !containerIDPattern.MatchString(c.ID) {
		return errors.New("worker runtime is not healthy")
	}
	raw, err := e.Runner.Run(ctx, false, "docker", "inspect", "--format", workerReadinessFormat, c.ID)
	if err != nil {
		return err
	}
	var fields []json.RawMessage
	if json.Unmarshal(raw, &fields) != nil || len(fields) != 3 {
		return errors.New("worker startup metadata not verified")
	}
	var exitCode int
	var init bool
	var address string
	if json.Unmarshal(fields[0], &exitCode) != nil || exitCode != 0 || json.Unmarshal(fields[1], &init) != nil || !init || json.Unmarshal(fields[2], &address) != nil {
		return errors.New("worker startup state or init differs")
	}
	ip, err := netip.ParseAddr(address)
	if err != nil {
		return errors.New("invalid worker direct IP")
	}
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil
	defer transport.CloseIdleConnections()
	client := &http.Client{Transport: transport, Timeout: 5 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	return verifyRamjetVersion(ctx, client, ip)
}

func workerProcessIdle(raw string) (bool, error) {
	lines := strings.Split(strings.TrimSpace(raw), "\n")
	if len(lines) < 1 || len(strings.Fields(lines[0])) < 2 {
		return false, errors.New("worker process metadata unavailable")
	}
	for _, line := range lines[1:] {
		tokens := strings.Fields(strings.ToLower(line))
		if len(tokens) < 2 {
			return false, errors.New("invalid worker process metadata")
		}
		for _, name := range tokens[1:] {
			if strings.Contains(name, "chrome") || strings.Contains(name, "renderer") {
				return false, nil
			}
		}
	}
	return true, nil
}
func workerConnectionsIdle(raw string) (bool, error) {
	lines := strings.Split(strings.TrimSpace(raw), "\n")
	if len(lines) < 1 || !strings.Contains(lines[0], "local_address") {
		return false, errors.New("worker connection metadata unavailable")
	}
	for _, line := range lines[1:] {
		fields := strings.Fields(line)
		if len(fields) < 4 {
			return false, errors.New("invalid worker connection metadata")
		}
		local := fields[1]
		pos := strings.LastIndex(local, ":")
		if pos < 0 {
			return false, errors.New("invalid worker local connection address")
		}
		if strings.EqualFold(local[pos+1:], "5F88") && fields[3] == "01" {
			return false, nil
		}
	}
	return true, nil
}
func (e Engine) ramjetQuiet(ctx context.Context, c Container) (bool, error) {
	if c.State != "running" || !containerIDPattern.MatchString(c.ID) {
		return false, errors.New("worker quiet check requires exact running container")
	}
	processes, err := e.Runner.Run(ctx, false, "docker", "top", c.ID, "-eo", "pid,comm")
	if err != nil {
		return false, err
	}
	ok, err := workerProcessIdle(string(processes))
	if err != nil || !ok {
		return ok, err
	}
	for _, name := range []string{"/proc/net/tcp", "/proc/net/tcp6"} {
		raw, err := e.Runner.Run(ctx, false, "docker", "exec", c.ID, "cat", name)
		if err != nil {
			return false, err
		}
		ok, err = workerConnectionsIdle(string(raw))
		if err != nil || !ok {
			return ok, err
		}
	}
	return true, nil
}
func (e Engine) ramjetIdleSamples(ctx context.Context, c Container, quiet func(context.Context, Container) (bool, error)) error {
	consecutive := 0
	for i := 0; i < 30; i++ {
		ok, err := quiet(ctx, c)
		if err != nil {
			return err
		}
		if ok {
			consecutive++
		} else {
			consecutive = 0
		}
		if consecutive >= 5 {
			ok, err = quiet(ctx, c)
			if err != nil || !ok {
				return errors.New("worker not idle at final sample")
			}
			return nil
		}
		if i < 29 {
			if err = e.Wait(ctx, 2*time.Second); err != nil {
				return err
			}
		}
	}
	return errors.New("worker did not remain idle")
}

type WorkerIdleEvidence struct {
	Target                      string `json:"target"`
	ContainerID                 string `json:"container_id"`
	ObservedCrawlerAndHTTPQuiet bool   `json:"observed_crawler_and_http_quiet"`
	VerifiedSamples             int    `json:"verified_samples"`
	// Not all background tasks are observable from process/socket activity.
	CompleteQueueDrainProven bool `json:"complete_queue_drain_proven"`
}

func (e Engine) WorkerIdle(ctx context.Context, t Target) (WorkerIdleEvidence, error) {
	report := WorkerIdleEvidence{Target: t.Key()}
	canonical, err := FindTarget(t.Host, t.Service)
	if err != nil || canonical != t || !isGoRamjet(t) {
		return report, errors.New("expected exact Go Ramjet target")
	}
	if err = e.checkHost(t.Host); err != nil {
		return report, err
	}
	if _, err = e.dockerStorage(ctx, t.Host); err != nil {
		return report, err
	}
	before, err := e.Snap(ctx)
	if err != nil {
		return report, err
	}
	current, err := TargetContainer(before, t)
	if err != nil || !healthy(current) {
		return report, errors.New("expected healthy worker runtime")
	}
	report.ContainerID = current.ID
	if err = e.ramjetIdleSamples(ctx, current, e.ramjetQuiet); err != nil {
		return report, err
	}
	after, err := e.Snap(ctx)
	if err != nil || !SiblingsUnchanged(before, after, "", "") {
		return report, errors.New("runtime changed during idle check")
	}
	report.ObservedCrawlerAndHTTPQuiet = true
	report.VerifiedSamples = 5
	return report, nil
}
