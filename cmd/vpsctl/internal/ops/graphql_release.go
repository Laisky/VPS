package ops

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"
)

func isGraphQL(t Target) bool {
	return t.Host == "b1" && t.Service == "graphql" && t.Profile == "application-workflow"
}
func isCompatibleApplication(t Target) bool { return isOneAPI(t) || isGraphQL(t) }

const graphqlTokenSource = "/var/lib/vps/credentials/observability/edge-token"
const graphqlTokenTarget = "/run/observability/edge-token"

func parseGraphQLModel(reader io.Reader, root, ref string) error {
	var doc struct {
		Name     string `json:"name"`
		Networks map[string]struct {
			Name string `json:"name"`
		} `json:"networks"`
		Services struct {
			GraphQL map[string]json.RawMessage `json:"graphql"`
		} `json:"services"`
	}
	dec := json.NewDecoder(io.LimitReader(reader, 2<<20))
	if dec.Decode(&doc) != nil || dec.Decode(new(any)) != io.EOF || doc.Name != "vps" || doc.Networks["default"].Name != "vps_default" {
		return errors.New("GraphQL candidate project not verified")
	}
	s := doc.Services.GraphQL
	allowed := map[string]bool{"image": true, "command": true, "depends_on": true, "dns": true, "env_file": true, "environment": true, "logging": true, "networks": true, "ports": true, "restart": true, "stop_grace_period": true, "sysctls": true, "volumes": true}
	for key := range s {
		if !allowed[key] {
			return errors.New("unqualified GraphQL Compose setting")
		}
	}
	var image, restart string
	var ports []struct {
		HostIP    string `json:"host_ip"`
		Published string `json:"published"`
		Target    int    `json:"target"`
		Protocol  string `json:"protocol"`
		Mode      string `json:"mode"`
	}
	var envfiles []struct {
		Path     string
		Required bool
	}
	var env map[string]string
	var volumes []struct {
		Type     string
		Source   string
		Target   string
		ReadOnly bool `json:"read_only"`
		Bind     *struct {
			CreateHostPath *bool `json:"create_host_path"`
		}
	}
	var networks map[string]json.RawMessage
	if json.Unmarshal(s["image"], &image) != nil || image != ref || json.Unmarshal(s["restart"], &restart) != nil || restart != "unless-stopped" ||
		json.Unmarshal(s["ports"], &ports) != nil || len(ports) != 1 || ports[0].HostIP != "100.122.41.16" || ports[0].Published != "17800" || ports[0].Target != 17800 || ports[0].Protocol != "tcp" || ports[0].Mode != "ingress" ||
		json.Unmarshal(s["env_file"], &envfiles) != nil || len(envfiles) != 1 || !envfiles[0].Required || envfiles[0].Path != filepath.Join(root, "configs/b1/graphql/runtime.env") ||
		json.Unmarshal(s["networks"], &networks) != nil || len(networks) != 1 || string(networks["default"]) != "null" ||
		json.Unmarshal(s["volumes"], &volumes) != nil || len(volumes) != 1 || volumes[0].Type != "bind" || volumes[0].Source != graphqlTokenSource || volumes[0].Target != graphqlTokenTarget || !volumes[0].ReadOnly || volumes[0].Bind == nil || (volumes[0].Bind.CreateHostPath == nil || *volumes[0].Bind.CreateHostPath) ||
		json.Unmarshal(s["environment"], &env) != nil {
		return errors.New("GraphQL network, runtime envfile or token mount contract differs")
	}
	expected := map[string]string{"APP_LOG_OTLP_ALLOW_PRIVATE_HTTP": "true", "APP_LOG_OTLP_ENDPOINT": oneAPIHTTP, "APP_LOG_OTLP_ENV": "production", "APP_LOG_OTLP_HOST": "b1", "APP_LOG_OTLP_TOKEN_FILE": graphqlTokenTarget, "APP_TRACE_OTLP_ENABLED": "true"}
	if len(env) != len(expected) {
		return errors.New("unqualified GraphQL telemetry setting")
	}
	for k, v := range expected {
		if env[k] != v {
			return errors.New("GraphQL telemetry endpoint or token file differs")
		}
	}
	return nil
}

func checkedTokenMetadata() error {
	// The app consumes this already-materialized file. Qualify only the exact
	// mount source's metadata; do not open or print the token.
	st, err := os.Lstat(graphqlTokenSource)
	if err != nil || !st.Mode().IsRegular() || st.Size() == 0 || st.Mode().Perm()&0007 != 0 {
		return errors.New("GraphQL token mount source metadata not verified")
	}
	return nil
}
func graphqlArgs(root, baseOverlay, overlay string, tail ...string) []string {
	args := []string{"compose", "-p", "vps", "--project-directory", root, "-f", "compose/b1.yml", "-f", baseOverlay}
	if overlay != "" {
		args = append(args, "-f", overlay)
	}
	return append(args, tail...)
}
func (e Engine) graphqlDriver(p ReleasePlan, baseOverlay string, probe func(context.Context, Container) error, edge func(context.Context) error, mount func() error) (imageDriver, error) {
	t := p.Target
	if !isGraphQL(t) || !validRevision(p.ExpectedSource) || baseOverlay == "" {
		return imageDriver{}, errors.New("invalid GraphQL activation contract")
	}
	projector, ok := e.Runner.(ProjectionRunner)
	if !ok {
		return imageDriver{}, errors.New("candidate projection unavailable")
	}
	validate := func(ctx context.Context, ref, overlay string) error {
		args := graphqlArgs(e.Root, baseOverlay, overlay, "config", "--no-interpolate", "--no-env-resolution", "--format", "json", "graphql")
		if err := projector.Project(ctx, "docker", args, func(r io.Reader) error { return parseGraphQLModel(r, e.Root, ref) }); err != nil {
			return err
		}
		if err := mount(); err != nil {
			return err
		}
		if err := edge(ctx); err != nil {
			return err
		}
		_, err := e.Runner.Run(ctx, true, "docker", graphqlArgs(e.Root, baseOverlay, overlay, "config", "--quiet")...)
		return err
	}
	return imageDriver{
		validate: validate, rollbackValidate: validate,
		modelHash: func(ctx context.Context, overlay string) (string, error) {
			raw, err := e.Runner.Run(ctx, false, "docker", graphqlArgs(e.Root, baseOverlay, overlay, "config", "--hash", "graphql")...)
			if err != nil {
				return "", err
			}
			parts := strings.Fields(string(raw))
			if len(parts) != 2 || parts[0] != "graphql" || !validConfigHash(parts[1]) {
				return "", errors.New("GraphQL model hash not verified")
			}
			return parts[1], nil
		},
		activate: func(ctx context.Context, overlay string) error {
			_, err := e.Runner.Run(ctx, true, "docker", graphqlArgs(e.Root, baseOverlay, overlay, "up", "-d", "--no-deps", "--no-build", "--pull", "never", "--force-recreate", "--wait", "--wait-timeout", "120", "graphql")...)
			return err
		},
		check: probe,
		orphanCheck: func(ctx context.Context, c Container) error {
			if err := e.checkApplicationActive(t, c); err != nil {
				return err
			}
			meta, err := e.image(ctx, c.Image)
			if err != nil || meta.ID != c.Image || !p.RollbackCompatible || meta.SourceRevision != p.PriorImageSource {
				return errors.New("prior GraphQL OCI source or reviewed compatibility differs")
			}
			return nil
		},
		verifyStage: func(ctx context.Context, ref, id string) error {
			meta, err := e.image(ctx, ref)
			if err != nil || meta.ID != id || !validRevision(p.ImageSource) || meta.SourceRevision != p.ImageSource {
				return errors.New("GraphQL staged OCI identity differs")
			}
			return nil
		},
		record: func(ctx context.Context, c Container) error { return e.recordApplicationActive(ctx, p, c) },
		rollbackGuard: func(ctx context.Context, current Container, pin PinReceipt, r *Recovery) error {
			return e.applicationRollbackCompatibility(ctx, t, current, pin, r)
		},
		canonical: func(ctx context.Context, c Container) (string, error) {
			if !validOriginalRef(t, c.ImageRef) {
				return "", errors.New("current GraphQL image reference unavailable")
			}
			return c.ImageRef, nil
		},
	}, nil
}

func (e Engine) graphqlEdge(ctx context.Context) error {
	_, err := e.oneAPIEdgeAddress(ctx)
	return err
}
func (e Engine) GraphQLResolvedRelease(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	return e.graphqlReleaseResolved(ctx, p, e.probeGraphQL, e.graphqlEdge, checkedTokenMetadata)
}
func (e Engine) graphqlReleaseResolved(ctx context.Context, p ReleasePlan, probe func(context.Context, Container) error, edge func(context.Context) error, mount func() error) (ReleaseResult, error) {
	if !isGraphQL(p.Target) {
		return ReleaseResult{}, errors.New("expected exact GraphQL target")
	}
	if err := validateApplicationApplyPlan(p); err != nil {
		return ReleaseResult{}, err
	}
	overlay, cleanup, err := writeOverlay(p.Target, p.Image)
	if err != nil {
		return ReleaseResult{}, err
	}
	defer cleanup()
	driver, err := e.graphqlDriver(p, overlay, probe, edge, mount)
	if err != nil {
		return ReleaseResult{}, err
	}
	return e.releaseWithDriver(ctx, p, driver)
}
func (e Engine) GraphQLResolvedRollback(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	return e.graphqlRollbackResolved(ctx, p, e.probeGraphQL, e.graphqlEdge, checkedTokenMetadata)
}
func (e Engine) graphqlRollbackResolved(ctx context.Context, p ReleasePlan, probe func(context.Context, Container) error, edge func(context.Context) error, mount func() error) (ReleaseResult, error) {
	t, err := FindTarget("b1", "graphql")
	if err != nil || t != p.Target {
		return ReleaseResult{}, errors.New("expected exact GraphQL rollback target")
	}
	if _, err = PlanRollback(t, p.RollbackRef, p.ExpectedCurrent, p.ExpectedSource); err != nil {
		return ReleaseResult{}, err
	}
	overlay, cleanup, err := writeOverlay(t, p.RollbackRef)
	if err != nil {
		return ReleaseResult{}, err
	}
	defer cleanup()
	driver, err := e.graphqlDriver(p, overlay, probe, edge, mount)
	if err != nil {
		return ReleaseResult{}, err
	}
	return e.rollbackWithDriver(ctx, p, driver)
}

func (e Engine) RunGraphQLRelease(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	if !isGraphQL(p.Target) {
		return ReleaseResult{}, errors.New("expected exact GraphQL target")
	}
	return e.runApplicationRelease(ctx, p)
}
func (e Engine) RunGraphQLRollback(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	if !isGraphQL(p.Target) {
		return ReleaseResult{}, errors.New("expected exact GraphQL target")
	}
	return e.runApplicationRollback(ctx, p)
}
func (e Engine) RunGraphQLRecoveryClear(ctx context.Context, t Target, expected, source string) error {
	if !isGraphQL(t) {
		return errors.New("expected exact GraphQL target")
	}
	return e.runApplicationRecoveryClear(ctx, t, expected, source)
}
func (e Engine) GraphQLResolvedRecoveryClear(ctx context.Context, t Target, expected, source string) error {
	target, err := FindTarget("b1", "graphql")
	if err != nil || t != target || !IsDigest(expected) {
		return errors.New("invalid GraphQL recovery target")
	}
	p := ReleasePlan{Target: t, ExpectedSource: source, ExpectedCurrent: expected}
	overlay, cleanup, err := writeOverlay(t, rollbackRef(t, expected))
	if err != nil {
		return err
	}
	defer cleanup()
	driver, err := e.graphqlDriver(p, overlay, e.probeGraphQL, e.graphqlEdge, checkedTokenMetadata)
	if err != nil {
		return err
	}
	return e.applicationRecoveryClearWithDriver(ctx, t, expected, source, driver)
}
func (e Engine) ResolvedApplicationRelease(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	switch {
	case isOneAPI(p.Target):
		return e.OneAPIResolvedRelease(ctx, p)
	case isGraphQL(p.Target):
		return e.GraphQLResolvedRelease(ctx, p)
	default:
		return ReleaseResult{}, errors.New("unqualified resolved application")
	}
}
func (e Engine) ResolvedApplicationRollback(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	switch {
	case isOneAPI(p.Target):
		return e.OneAPIResolvedRollback(ctx, p)
	case isGraphQL(p.Target):
		return e.GraphQLResolvedRollback(ctx, p)
	default:
		return ReleaseResult{}, errors.New("unqualified resolved application")
	}
}
func (e Engine) ResolvedApplicationRecoveryClear(ctx context.Context, t Target, expected, source string) error {
	switch {
	case isOneAPI(t):
		return e.OneAPIResolvedRecoveryClear(ctx, t, expected, source)
	case isGraphQL(t):
		return e.GraphQLResolvedRecoveryClear(ctx, t, expected, source)
	default:
		return errors.New("unqualified resolved application")
	}
}
