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
