package ops

import (
	"context"
	"errors"
)

type HealthReport struct {
	Container    Container `json:"container"`
	RuntimeReady bool      `json:"runtime_ready"`
	Dormant      bool      `json:"dormant"`
	Application  string    `json:"application_probe"`
}

func (e Engine) Health(ctx context.Context, host, service string, probe func(context.Context, string) error) ([]HealthReport, error) {
	containers, err := e.Status(ctx, host, service)
	if err != nil {
		return nil, err
	}
	if len(containers) == 0 {
		return nil, errors.New("no selected containers")
	}
	out := make([]HealthReport, 0, len(containers))
	var failed bool
	for _, c := range containers {
		report := HealthReport{Container: c, RuntimeReady: healthy(c), Application: "not configured"}
		target, err := FindTarget(host, c.Service)
		if err == nil && target.Profile == "dormant" {
			report.Dormant = true
			report.Application = "inactive by design"
			if c.State == "running" {
				report.Application = "unexpected dormant runtime"
				failed = true
			}
			out = append(out, report)
			continue
		}
		if err != nil {
			report.Application = "unknown service"
			failed = true
		} else {
			report.Application = e.runtimeApplicationProbe(ctx, target, c, probe)
		}
		if !report.RuntimeReady || report.Application == "failed" {
			failed = true
		}
		out = append(out, report)
	}
	if failed {
		return out, errors.New("one or more checked services failed readiness")
	}
	return out, nil
}

type StorageReport struct {
	DockerRoot     string `json:"docker_root"`
	TotalBytes     uint64 `json:"total_bytes"`
	AvailableBytes uint64 `json:"available_bytes"`
	FloorBytes     uint64 `json:"floor_bytes"`
	ReserveBytes   uint64 `json:"reserve_bytes"`
	BudgetBytes    uint64 `json:"requested_budget_bytes"`
	Sufficient     bool   `json:"sufficient"`
}

func (e Engine) Storage(ctx context.Context, host string, budget uint64) (StorageReport, error) {
	var report StorageReport
	if err := e.checkHost(host); err != nil {
		return report, err
	}
	root, err := e.dockerStorage(ctx, host)
	if err != nil {
		return report, err
	}
	total, available, err := e.Disk(root)
	if err != nil || total == 0 {
		return report, errors.New("disk capacity cannot be verified")
	}
	floor := (total + 4) / 5
	ok := available >= floor && available-floor >= reserve && budget <= available-floor-reserve
	report = StorageReport{root, total, available, floor, reserve, budget, ok}
	if !ok {
		return report, errors.New("insufficient Docker storage headroom")
	}
	return report, nil
}

func applicationProbe(ctx context.Context, target Target, c Container, probe func(context.Context, string) error) string {
	if profile, ok := staticProfile(target); ok {
		if healthy(c) && c.NativePort == "100.122.41.16:"+profile.published && probe(ctx, target.Probe) == nil && probe(ctx, profile.public) == nil {
			return "native and public verified"
		}
		return "failed"
	}
	if target.Probe == "" {
		return "not configured"
	}
	if !healthy(c) || probe(ctx, target.Probe) != nil {
		return "failed"
	}
	public := ""
	switch target.Probe {
	case oneAPINative:
		public = oneAPIPublic
	case accountingNative:
		public = accountingPublic
	}
	if public != "" {
		if probe(ctx, public) != nil {
			return "failed"
		}
		return "native and public verified"
	}
	return "native verified"
}

func (e Engine) runtimeApplicationProbe(ctx context.Context, t Target, c Container, probe func(context.Context, string) error) string {
	if isGoRamjet(t) {
		if e.probeRamjet(ctx, c) != nil {
			return "failed"
		}
		return "direct native version verified"
	}
	if isGraphQL(t) {
		if e.probeGraphQL(ctx, c) != nil {
			return "failed"
		}
		return "direct native MCP verified"
	}
	return applicationProbe(ctx, t, c, probe)
}
