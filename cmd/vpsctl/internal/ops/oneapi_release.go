package ops

import (
	"context"
	"errors"
	"io"
	"os"
	"strings"
)

func isOneAPI(t Target) bool {
	return t.Host == "b1" && t.Service == "oneapi" && t.Profile == "application-workflow"
}

func oneAPIOverlayArgs(root, overlay string, tail ...string) []string {
	args := oneAPIComposeArgs(root)
	if overlay != "" {
		args = append(args, "-f", overlay)
	}
	return append(args, tail...)
}

func (e Engine) oneAPIDriver(p ReleasePlan, token string, probe func(context.Context, string) error, transportProbe func(context.Context, oneAPITransport) error) (imageDriver, error) {
	t, source, imageSource := p.Target, p.ExpectedSource, p.ImageSource
	if !isOneAPI(t) || !validRevision(source) || !edgeBearer.MatchString(token) {
		return imageDriver{}, errors.New("invalid OneAPI activation contract")
	}
	projector, ok := e.Runner.(ProjectionRunner)
	if !ok {
		return imageDriver{}, errors.New("private candidate projection unavailable")
	}
	validate := func(ctx context.Context, ref, overlay string) error {
		var proof oneAPITransport
		if err := projector.Project(ctx, "docker", oneAPIOverlayArgs(e.Root, overlay, "config", "--format", "json", "oneapi"), func(r io.Reader) error {
			var err error
			proof, err = parseOneAPIModel(r, ref, token)
			return err
		}); err != nil {
			return err
		}
		return transportProbe(ctx, proof)
	}
	return imageDriver{
		validate:         validate,
		rollbackValidate: validate,
		modelHash: func(ctx context.Context, overlay string) (string, error) {
			raw, err := e.Runner.Run(ctx, false, "docker", oneAPIOverlayArgs(e.Root, overlay, "config", "--hash", "oneapi")...)
			if err != nil {
				return "", err
			}
			parts := strings.Fields(string(raw))
			if len(parts) != 2 || parts[0] != "oneapi" || !validConfigHash(parts[1]) {
				return "", errors.New("OneAPI model hash not verified")
			}
			return parts[1], nil
		},
		activate: func(ctx context.Context, overlay string) error {
			_, err := e.Runner.Run(ctx, true, "docker", oneAPIOverlayArgs(e.Root, overlay, "up", "-d", "--no-deps", "--no-build", "--force-recreate", "--timeout", "420", "--pull", "never", "oneapi")...)
			return err
		},
		check: func(ctx context.Context, c Container) error {
			if applicationProbe(ctx, t, c, probe) != "native and public verified" {
				return errors.New("OneAPI native/public readiness failed")
			}
			return nil
		},
		orphanCheck: func(ctx context.Context, c Container) error {
			if err := e.checkApplicationActive(t, c); err != nil {
				return err
			}
			meta, err := e.image(ctx, c.Image)
			if err != nil || meta.ID != c.Image || !p.RollbackCompatible || meta.SourceRevision != p.PriorImageSource {
				return errors.New("prior OCI source or reviewed schema compatibility differs")
			}
			return nil
		},
		verifyStage: func(ctx context.Context, ref, id string) error {
			meta, err := e.image(ctx, ref)
			if err != nil || meta.ID != id || !validRevision(imageSource) || meta.SourceRevision != imageSource {
				return errors.New("OneAPI OCI source revision mismatch")
			}
			return nil
		},
		record: func(ctx context.Context, c Container) error { return e.recordApplicationActive(ctx, p, c) },
		rollbackGuard: func(ctx context.Context, current Container, pin PinReceipt, r *Recovery) error {
			return e.applicationRollbackCompatibility(ctx, t, current, pin, r)
		},
		canonical: func(ctx context.Context, c Container) (string, error) {
			if !validOriginalRef(t, c.ImageRef) {
				return "", errors.New("current OneAPI runtime reference is not qualified")
			}
			return c.ImageRef, nil
		},
	}, nil
}

func (e Engine) OneAPIResolvedRelease(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	token, ok := os.LookupEnv("EDGE_TOKEN")
	if !ok {
		return ReleaseResult{}, errors.New("resolved telemetry authentication unavailable")
	}
	return e.oneAPIReleaseWithToken(ctx, p, token, Probe, e.probeOneAPITransport, func(ref string) error { return os.Setenv("ONEAPI_IMAGE", ref) })
}
func (e Engine) oneAPIReleaseWithToken(ctx context.Context, p ReleasePlan, token string, probe func(context.Context, string) error, transportProbe func(context.Context, oneAPITransport) error, setImage func(string) error) (ReleaseResult, error) {
	if err := validateApplicationApplyPlan(p); err != nil {
		return ReleaseResult{}, err
	}
	if err := setImage(p.Image); err != nil {
		return ReleaseResult{}, errors.New("cannot set exact public image identity")
	}
	driver, err := e.oneAPIDriver(p, token, probe, transportProbe)
	if err != nil {
		return ReleaseResult{}, err
	}
	return e.releaseWithDriver(ctx, p, driver)
}
func (e Engine) OneAPIResolvedRollback(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	token, ok := os.LookupEnv("EDGE_TOKEN")
	if !ok {
		return ReleaseResult{}, errors.New("resolved telemetry authentication unavailable")
	}
	return e.oneAPIRollbackWithToken(ctx, p, token, Probe, e.probeOneAPITransport, func(ref string) error { return os.Setenv("ONEAPI_IMAGE", ref) })
}
func (e Engine) oneAPIRollbackWithToken(ctx context.Context, p ReleasePlan, token string, probe func(context.Context, string) error, transportProbe func(context.Context, oneAPITransport) error, setImage func(string) error) (ReleaseResult, error) {
	t, err := FindTarget("b1", "oneapi")
	if err != nil || t != p.Target {
		return ReleaseResult{}, errors.New("target mismatch")
	}
	if _, err = PlanRollback(t, p.RollbackRef, p.ExpectedCurrent, p.ExpectedSource); err != nil {
		return ReleaseResult{}, err
	}
	if err = setImage(p.RollbackRef); err != nil {
		return ReleaseResult{}, errors.New("cannot set exact local rollback identity")
	}
	driver, err := e.oneAPIDriver(p, token, probe, transportProbe)
	if err != nil {
		return ReleaseResult{}, err
	}
	return e.rollbackWithDriver(ctx, p, driver)
}
func (e Engine) OneAPIResolvedRecoveryClear(ctx context.Context, t Target, expected, source string) error {
	token, ok := os.LookupEnv("EDGE_TOKEN")
	if !ok {
		return errors.New("resolved telemetry authentication unavailable")
	}
	return e.oneAPIRecoveryClearWithToken(ctx, t, expected, source, token, Probe, e.probeOneAPITransport, func(ref string) error { return os.Setenv("ONEAPI_IMAGE", ref) })
}
func (e Engine) oneAPIRecoveryClearWithToken(ctx context.Context, t Target, expected, source, token string, probe func(context.Context, string) error, transportProbe func(context.Context, oneAPITransport) error, setImage func(string) error) error {
	canonical, err := FindTarget("b1", "oneapi")
	if err != nil || t != canonical || !IsDigest(expected) {
		return errors.New("invalid OneAPI recovery target")
	}
	if err = setImage(rollbackRef(t, expected)); err != nil {
		return errors.New("cannot set typed recovered base image")
	}
	driver, err := e.oneAPIDriver(ReleasePlan{Target: t, ExpectedSource: source, ExpectedCurrent: expected}, token, probe, transportProbe)
	if err != nil {
		return err
	}
	return e.applicationRecoveryClearWithDriver(ctx, t, expected, source, driver)
}
