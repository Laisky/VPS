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

type OneAPIPreflightEvidence struct {
	Target                     string `json:"target"`
	Image                      string `json:"image"`
	ImageSource                string `json:"image_source_revision"`
	VPSSource                  string `json:"vps_source_revision"`
	ExpectedCurrent            string `json:"expected_current"`
	Transport                  string `json:"telemetry_transport,omitempty"`
	CurrentHealthy             bool   `json:"current_healthy"`
	ImageStagedAndVerified     bool   `json:"image_staged_and_verified"`
	TelemetryAdmissionVerified bool   `json:"telemetry_admission_verified"`
	SiblingsUnchanged          bool   `json:"siblings_unchanged"`
	PreflightVerified          bool   `json:"preflight_verified"`
}

func OneAPIPreflightPlan(p ReleasePlan, imageSource string) (OneAPIPreflightEvidence, error) {
	report := OneAPIPreflightEvidence{Target: p.Target.Key(), Image: p.Image, ImageSource: imageSource, VPSSource: p.ExpectedSource, ExpectedCurrent: p.ExpectedCurrent}
	target, err := FindTarget("b1", "oneapi")
	if err != nil || p.Target != target {
		return report, errors.New("expected exact B1 OneAPI target")
	}
	if _, err = Plan(target, p.Image, p.ExpectedCurrent, p.BudgetBytes, p.ExpectedSource); err != nil {
		return report, err
	}
	if p.ImageSource != "" && p.ImageSource != imageSource {
		return report, errors.New("image source differs from reviewed plan")
	}
	if !validRevision(imageSource) || !validRevision(p.ExpectedSource) {
		return report, errors.New("exact OneAPI OCI revision and reviewed VPS source required")
	}
	return report, nil
}

func cleanVaultInputs(env []string) []string {
	out := make([]string, 0, len(env))
	for _, entry := range env {
		k, _, _ := strings.Cut(entry, "=")
		if k == "EDGE_TOKEN" || k == "ONEAPI_IMAGE" || strings.HasPrefix(k, "VPS_OP_") || strings.HasPrefix(k, "VPS_RESOLVED_") {
			continue
		}
		out = append(out, entry)
	}
	return out
}
func oneAPIComposeArgs(root string, tail ...string) []string {
	return append([]string{"compose", "--compatibility", "-p", "vps", "--project-directory", root, "-f", "compose/b1.yml", "-f", "compose/overlays/b1/one-api.yml", "-f", "compose/overlays/b1/one-api-image.yml"}, tail...)
}

// RunOneAPIPreflight invokes this same binary under the existing fixed native
// vault launcher. The selected model, token and auth probe stay in the child;
// only the explicitly typed evidence reaches the parent.
func (e Engine) RunOneAPIPreflight(ctx context.Context, p ReleasePlan, imageSource string) (OneAPIPreflightEvidence, error) {
	report, err := OneAPIPreflightPlan(p, imageSource)
	if err != nil {
		return report, err
	}
	var got OneAPIPreflightEvidence
	if err = e.runApplicationVaultChild(ctx, p, "preflight", imageSource, &got); err != nil {
		return got, err
	}
	if got.Target != report.Target || got.Image != report.Image || got.ImageSource != report.ImageSource || got.VPSSource != report.VPSSource || got.ExpectedCurrent != report.ExpectedCurrent || !got.PreflightVerified || !got.TelemetryAdmissionVerified || !got.SiblingsUnchanged || !got.CurrentHealthy {
		return report, errors.New("preflight evidence does not match reviewed plan")
	}
	return got, nil
}

// OneAPIResolvedPreflight is called only inside the dedicated child after the
// current approved vault launcher has resolved its inputs. It is read-only:
// even success must be repeated in the same resolved process as activation.
func (e Engine) OneAPIResolvedPreflight(ctx context.Context, p ReleasePlan, imageSource string) (OneAPIPreflightEvidence, error) {
	token, ok := os.LookupEnv("EDGE_TOKEN")
	if !ok {
		return OneAPIPreflightEvidence{}, errors.New("resolved telemetry authentication unavailable")
	}
	return e.oneAPIResolvedPreflight(ctx, p, imageSource, token, Probe, e.probeOneAPITransport, func(ref string) error { return os.Setenv("ONEAPI_IMAGE", ref) })
}

func (e Engine) oneAPIResolvedPreflight(ctx context.Context, p ReleasePlan, imageSource, token string, probe func(context.Context, string) error, probeTransport func(context.Context, oneAPITransport) error, setImage func(string) error) (OneAPIPreflightEvidence, error) {
	report, err := OneAPIPreflightPlan(p, imageSource)
	if err != nil {
		return report, err
	}
	if err = e.verifySource(ctx, p.Target, p.ExpectedSource); err != nil {
		return report, err
	}
	unlock, err := e.Lock(p.Target.Host)
	if err != nil {
		return report, err
	}
	defer unlock()
	if err = e.noRecovery(p.Target.Host); err != nil {
		return report, err
	}
	storage, err := e.dockerStorage(ctx, p.Target.Host)
	if err != nil {
		return report, err
	}
	before, err := e.Snap(ctx)
	if err != nil {
		return report, err
	}
	current, err := TargetContainer(before, p.Target)
	if err != nil || current.Image != p.ExpectedCurrent || applicationProbe(ctx, p.Target, current, probe) != "native and public verified" {
		return report, errors.New("current OneAPI baseline not healthy")
	}
	report.CurrentHealthy = true
	if !edgeBearer.MatchString(token) {
		return report, errors.New("resolved telemetry authentication unavailable")
	}
	// This is a single-purpose CLI child. The immutable public candidate ref
	// is the only value set by the program; EDGE_TOKEN is not changed or printed.
	if err = setImage(p.Image); err != nil {
		return report, errors.New("cannot set public candidate identity")
	}
	projector, ok := e.Runner.(ProjectionRunner)
	if !ok {
		return report, errors.New("private configuration projection unavailable")
	}
	var proof oneAPITransport
	if err = projector.Project(ctx, "docker", oneAPIComposeArgs(e.Root, "config", "--format", "json", "oneapi"), func(r io.Reader) error {
		var err error
		proof, err = parseOneAPIModel(r, p.Image, token)
		return err
	}); err != nil {
		return report, err
	}
	report.Transport = proof.kind
	if err = probeTransport(ctx, proof); err != nil {
		return report, err
	}
	report.TelemetryAdmissionVerified = true
	// Only an existing immutable local candidate can establish the OCI source
	// assertion here. Missing image is not pulled by a read-only preflight.
	budget := p.BudgetBytes
	if meta, err := e.image(ctx, p.Image); err == nil {
		if meta.SourceRevision != imageSource {
			return report, errors.New("staged image OCI revision differs")
		}
		report.ImageStagedAndVerified = true
		budget = 0
	}
	if err = e.checkDisk(storage, budget); err != nil {
		return report, err
	}
	after, err := e.Snap(ctx)
	if err != nil || !SiblingsUnchanged(before, after, "", "") {
		return report, errors.New("container state changed during preflight")
	}
	if err = e.verifySource(ctx, p.Target, p.ExpectedSource); err != nil {
		return report, err
	}
	report.SiblingsUnchanged = true
	report.PreflightVerified = true
	return report, nil
}

// runApplicationVaultChild accepts only compiled operation names. It never passes
// user commands to a shell, captures raw resolved settings, or prints stderr.
func (e Engine) runApplicationVaultChild(ctx context.Context, p ReleasePlan, mode, imageSource string, result any) error {
	if err := e.verifySource(ctx, p.Target, p.ExpectedSource); err != nil {
		return err
	}
	refs, err := vaultReferences(e.Root, p.Target.Host)
	if err != nil {
		return err
	}
	op, err := e.OpPath()
	if err != nil {
		return err
	}
	exe, err := os.Executable()
	if err != nil {
		return errors.New("cannot identify typed command")
	}
	exe, err = filepath.EvalSymlinks(exe)
	if err != nil || !filepath.IsAbs(exe) {
		return errors.New("cannot verify typed command path")
	}
	st, err := os.Stat(exe)
	if err != nil || !st.Mode().IsRegular() || st.Mode().Perm()&0111 == 0 || st.Mode().Perm()&0022 != 0 {
		return errors.New("typed command executable mode not verified")
	}
	dir, err := os.MkdirTemp("", "vpsctl-oneapi-plan-")
	if err != nil {
		return errors.New("cannot create private plan")
	}
	path := filepath.Join(dir, "plan.json")
	defer func() { _ = os.Remove(path); _ = os.Remove(dir) }()
	if err = atomicJSON(path, p); err != nil {
		return err
	}
	args := append([]string{"run"}, refs...)
	args = append(args, "--", "./scripts/vault-compose-env.py", exe)
	switch mode {
	case "preflight":
		args = append(args, "oneapi-preflight", "--plan", path, "--image-source", imageSource, "--root", e.Root, "--resolved")
	case "release":
		args = append(args, "release", "--plan", path, "--root", e.Root, "--resolved", "--apply")
	case "rollback":
		args = append(args, "rollback", "--plan", path, "--root", e.Root, "--resolved", "--apply")
	case "clear":
		args = append(args, "recovery-clear", "--host", p.Target.Host, "--service", p.Target.Service, "--expected-source", p.ExpectedSource, "--expected-current", p.ExpectedCurrent, "--root", e.Root, "--resolved", "--apply")
	default:
		return errors.New("unknown internal vault operation")
	}
	cmd := (ExecRunner{Dir: e.Root}).command(ctx, op, args...)
	cmd.Env = cleanVaultInputs(cmd.Env)
	return runProjection(cmd, func(r io.Reader) error {
		d := json.NewDecoder(r)
		d.DisallowUnknownFields()
		if d.Decode(result) != nil || d.Decode(new(any)) != io.EOF {
			return errors.New("invalid private operation evidence")
		}
		return nil
	})
}
func (e Engine) RunOneAPIRelease(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	if !isOneAPI(p.Target) {
		return ReleaseResult{}, errors.New("expected exact OneAPI target")
	}
	return e.runApplicationRelease(ctx, p)
}
func (e Engine) runApplicationRelease(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	var result ReleaseResult
	if err := validateApplicationApplyPlan(p); err != nil {
		return result, err
	}
	if err := e.runApplicationVaultChild(ctx, p, "release", "", &result); err != nil {
		return result, err
	}
	if !result.Accepted || result.RecoveryPending || !IsDigest(result.Image) || result.Previous != p.ExpectedCurrent {
		return result, errors.New("release evidence not accepted")
	}
	return result, nil
}
func (e Engine) RunOneAPIRollback(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	if !isOneAPI(p.Target) {
		return ReleaseResult{}, errors.New("expected exact OneAPI target")
	}
	return e.runApplicationRollback(ctx, p)
}
func (e Engine) runApplicationRollback(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	var result ReleaseResult
	target, err := FindTarget(p.Target.Host, p.Target.Service)
	if err != nil || p.Target != target || !isCompatibleApplication(target) {
		return result, errors.New("expected exact qualified application rollback target")
	}
	if _, err = PlanRollback(target, p.RollbackRef, p.ExpectedCurrent, p.ExpectedSource); err != nil {
		return result, err
	}
	if err = e.runApplicationVaultChild(ctx, p, "rollback", "", &result); err != nil {
		return result, err
	}
	expected, err := rollbackID(target, p.RollbackRef)
	if err != nil || !result.Accepted || !result.RolledBack || !result.RecoveryPending || result.Image != expected || result.RollbackRef != p.RollbackRef || result.Previous != p.ExpectedCurrent {
		return result, errors.New("rollback evidence not accepted")
	}
	return result, nil
}
func (e Engine) RunOneAPIRecoveryClear(ctx context.Context, t Target, expected, source string) error {
	if !isOneAPI(t) {
		return errors.New("expected exact OneAPI target")
	}
	return e.runApplicationRecoveryClear(ctx, t, expected, source)
}
func (e Engine) runApplicationRecoveryClear(ctx context.Context, t Target, expected, source string) error {
	target, err := FindTarget(t.Host, t.Service)
	if err != nil || t != target || !isCompatibleApplication(t) || !IsDigest(expected) || !validRevision(source) {
		return errors.New("invalid qualified application recovery target")
	}
	p := ReleasePlan{Target: t, ExpectedSource: source, ExpectedCurrent: expected}
	var result struct {
		Target  string `json:"target"`
		Cleared bool   `json:"recovery_cleared"`
	}
	if err = e.runApplicationVaultChild(ctx, p, "clear", "", &result); err != nil {
		return err
	}
	if result.Target != t.Key() || !result.Cleared {
		return errors.New("recovery clear evidence not verified")
	}
	return nil
}
