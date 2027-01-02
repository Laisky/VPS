package ops

import (
	"context"
	"encoding/json"
	"errors"
	"reflect"
	"strings"
	"time"
)

const workerRuntimeFormat = `[{{json .Config.Cmd}},{{json .HostConfig.Init}},{{json .HostConfig.RestartPolicy.Name}},{{json .HostConfig.LogConfig.Type}},{{json .HostConfig.LogConfig.Config}},{{json .HostConfig.NetworkMode}},{{json .Mounts}}]`

func (e Engine) matchesWorkerRuntime(ctx context.Context, t Target, c Container, model workerModel) error {
	raw, err := e.Runner.Run(ctx, false, "docker", "inspect", "--format", workerRuntimeFormat, c.ID)
	if err != nil {
		return err
	}
	var fields []json.RawMessage
	if json.Unmarshal(raw, &fields) != nil || len(fields) != 7 {
		return errors.New("current worker metadata unavailable")
	}
	var cmd []string
	var init bool
	var restart, driver, network string
	var opts map[string]string
	var mounts []struct {
		Type        string
		Source      string
		Destination string
		RW          bool
	}
	for i, p := range []any{&cmd, &init, &restart, &driver, &opts, &network, &mounts} {
		if json.Unmarshal(fields[i], p) != nil {
			return errors.New("invalid current worker metadata")
		}
	}
	if !reflect.DeepEqual(cmd, model.Command) || !init || restart != "always" || driver != model.LogDriver || !reflect.DeepEqual(opts, model.LogOptions) || network != "vps_default" {
		return errors.New("current worker command/init/restart/logging/network differs")
	}
	if t.Host == "home" && len(mounts) != 0 {
		return errors.New("Home worker has unexpected mounts")
	}
	if t.Host == "b1" && (len(mounts) != 1 || mounts[0].Type != "bind" || mounts[0].Source != graphqlTokenSource || mounts[0].Destination != graphqlTokenTarget || mounts[0].RW) {
		return errors.New("B1 worker has unexpected token mount")
	}
	return nil
}

type workerChecks struct {
	probe func(context.Context, Container) error
	quiet func(context.Context, Container) (bool, error)
	edge  func(context.Context) error
	mount func() error
}

func (e Engine) ramjetChecks() workerChecks {
	return workerChecks{e.probeRamjet, e.ramjetQuiet, e.graphqlEdge, checkedTokenMetadata}
}

func (e Engine) ramjetDriver(p ReleasePlan, baseOverlay string, checks workerChecks) (imageDriver, error) {
	t := p.Target
	if !isGoRamjet(t) || !validRevision(p.ExpectedSource) || baseOverlay == "" {
		return imageDriver{}, errors.New("invalid Go Ramjet activation contract")
	}
	var model workerModel
	validate := func(ctx context.Context, ref, overlay string) error {
		var err error
		model, err = e.workerModel(ctx, t, baseOverlay, overlay, ref)
		if err != nil {
			return err
		}
		if t.Host == "b1" {
			if err = checks.mount(); err != nil {
				return err
			}
			if err = checks.edge(ctx); err != nil {
				return err
			}
		}
		_, err = e.Runner.Run(ctx, true, "docker", ramjetArgs(e.Root, t.Host, "vps", baseOverlay, overlay, "config", "--quiet")...)
		return err
	}
	return imageDriver{
		validate: validate,
		rollbackValidate: func(ctx context.Context, ref, overlay string) error {
			if err := validate(ctx, ref, overlay); err != nil {
				return err
			}
			return e.checkRamjetOffline(ctx, t, baseOverlay, ref, model)
		},
		modelHash: func(ctx context.Context, overlay string) (string, error) {
			raw, err := e.Runner.Run(ctx, false, "docker", ramjetArgs(e.Root, t.Host, "vps", baseOverlay, overlay, "config", "--hash", "go-ramjet")...)
			if err != nil {
				return "", err
			}
			parts := strings.Fields(string(raw))
			if len(parts) != 2 || parts[0] != "go-ramjet" || !validConfigHash(parts[1]) {
				return "", errors.New("worker model hash not verified")
			}
			return parts[1], nil
		},
		activate: func(ctx context.Context, overlay string) error {
			states, err := e.Snap(ctx)
			if err != nil {
				return err
			}
			current, err := TargetContainer(states, t)
			if err != nil {
				// A recovery may have to recreate a missing target; never silently
				// ignore duplicate target containers or an absent regular baseline.
				matches := 0
				for _, c := range states {
					if c.Project == "vps" && c.Service == t.Service {
						matches++
					}
				}
				if overlay == "" || matches != 0 {
					return err
				}
			} else {
				if overlay == "" && current.Image != p.ExpectedCurrent {
					return errors.New("worker baseline changed before activation")
				}
				if current.State == "running" {
					if err = e.matchesWorkerRuntime(ctx, t, current, model); err != nil {
						return err
					}
					ok, err := checks.quiet(ctx, current)
					if err != nil || !ok {
						return errors.New("worker busy at final activation check")
					}
				} else if overlay == "" {
					return errors.New("regular worker release requires running target")
				}
			}
			_, err = e.Runner.Run(ctx, true, "docker", ramjetArgs(e.Root, t.Host, "vps", baseOverlay, overlay, "up", "-d", "--no-deps", "--no-build", "--pull", "never", "--force-recreate", "go-ramjet")...)
			return err
		},
		check: checks.probe,
		stabilize: func(ctx context.Context, c Container) error {
			if err := e.Wait(ctx, 20*time.Second); err != nil {
				return err
			}
			states, err := e.Snap(ctx)
			if err != nil {
				return err
			}
			current, err := TargetContainer(states, t)
			if err != nil || current != c {
				return errors.New("worker changed during stabilization")
			}
			if err = e.matchesWorkerRuntime(ctx, t, current, model); err != nil {
				return err
			}
			return checks.probe(ctx, current)
		},
		orphanCheck: func(ctx context.Context, c Container) error {
			if err := e.checkApplicationActive(t, c); err != nil {
				return err
			}
			meta, err := e.image(ctx, c.Image)
			if err != nil || meta.ID != c.Image || !p.RollbackCompatible || meta.SourceRevision != p.PriorImageSource {
				return errors.New("prior worker OCI source or reviewed task compatibility differs")
			}
			return e.matchesWorkerRuntime(ctx, t, c, model)
		},
		verifyStage: func(ctx context.Context, ref, id string) error {
			meta, err := e.image(ctx, ref)
			if err != nil || meta.ID != id || !validRevision(p.ImageSource) || meta.SourceRevision != p.ImageSource {
				return errors.New("worker candidate OCI source mismatch")
			}
			if err = e.checkRamjetOffline(ctx, t, baseOverlay, ref, model); err != nil {
				return err
			}
			states, err := e.Snap(ctx)
			if err != nil {
				return err
			}
			current, err := TargetContainer(states, t)
			if err != nil || current.Image != p.ExpectedCurrent {
				return errors.New("worker prior runtime changed during config check")
			}
			if err = e.matchesWorkerRuntime(ctx, t, current, model); err != nil {
				return err
			}
			return e.ramjetIdleSamples(ctx, current, checks.quiet)
		},
		record: func(ctx context.Context, c Container) error { return e.recordApplicationActive(ctx, p, c) },
		rollbackGuard: func(ctx context.Context, current Container, pin PinReceipt, r *Recovery) error {
			return e.applicationRollbackCompatibility(ctx, t, current, pin, r)
		},
		canonical: func(ctx context.Context, c Container) (string, error) {
			if !validOriginalRef(t, c.ImageRef) {
				return "", errors.New("current worker image reference unavailable")
			}
			return c.ImageRef, nil
		},
	}, nil
}

func (e Engine) RunGoRamjetRelease(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	if !isGoRamjet(p.Target) {
		return ReleaseResult{}, errors.New("invalid Go Ramjet target")
	}
	return e.runApplicationRelease(ctx, p)
}
func (e Engine) RunGoRamjetRollback(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	if !isGoRamjet(p.Target) {
		return ReleaseResult{}, errors.New("invalid Go Ramjet target")
	}
	return e.runApplicationRollback(ctx, p)
}
func (e Engine) RunGoRamjetRecoveryClear(ctx context.Context, t Target, expected, source string) error {
	if !isGoRamjet(t) {
		return errors.New("invalid Go Ramjet target")
	}
	return e.runApplicationRecoveryClear(ctx, t, expected, source)
}
func (e Engine) GoRamjetResolvedRelease(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	return e.goRamjetResolvedRelease(ctx, p, e.ramjetChecks())
}
func (e Engine) goRamjetResolvedRelease(ctx context.Context, p ReleasePlan, checks workerChecks) (ReleaseResult, error) {
	if !isGoRamjet(p.Target) {
		return ReleaseResult{}, errors.New("invalid Go Ramjet target")
	}
	if err := validateApplicationApplyPlan(p); err != nil {
		return ReleaseResult{}, err
	}
	overlay, cleanup, err := writeOverlay(p.Target, p.Image)
	if err != nil {
		return ReleaseResult{}, err
	}
	defer cleanup()
	driver, err := e.ramjetDriver(p, overlay, checks)
	if err != nil {
		return ReleaseResult{}, err
	}
	return e.releaseWithDriver(ctx, p, driver)
}
func (e Engine) GoRamjetResolvedRollback(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	return e.goRamjetResolvedRollback(ctx, p, e.ramjetChecks())
}
func (e Engine) goRamjetResolvedRollback(ctx context.Context, p ReleasePlan, checks workerChecks) (ReleaseResult, error) {
	t, err := FindTarget(p.Target.Host, "go-ramjet")
	if err != nil || t != p.Target || !isGoRamjet(t) {
		return ReleaseResult{}, errors.New("invalid worker rollback target")
	}
	if _, err = PlanRollback(t, p.RollbackRef, p.ExpectedCurrent, p.ExpectedSource); err != nil {
		return ReleaseResult{}, err
	}
	overlay, cleanup, err := writeOverlay(t, p.RollbackRef)
	if err != nil {
		return ReleaseResult{}, err
	}
	defer cleanup()
	driver, err := e.ramjetDriver(p, overlay, checks)
	if err != nil {
		return ReleaseResult{}, err
	}
	return e.rollbackWithDriver(ctx, p, driver)
}
func (e Engine) GoRamjetResolvedRecoveryClear(ctx context.Context, t Target, expected, source string) error {
	canonical, err := FindTarget(t.Host, "go-ramjet")
	if err != nil || canonical != t || !isGoRamjet(t) || !IsDigest(expected) {
		return errors.New("invalid worker recovery target")
	}
	p := ReleasePlan{Target: t, ExpectedSource: source, ExpectedCurrent: expected}
	overlay, cleanup, err := writeOverlay(t, rollbackRef(t, expected))
	if err != nil {
		return err
	}
	defer cleanup()
	driver, err := e.ramjetDriver(p, overlay, e.ramjetChecks())
	if err != nil {
		return err
	}
	return e.applicationRecoveryClearWithDriver(ctx, t, expected, source, driver)
}
