package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"os/signal"
	"path/filepath"
	"runtime"
	"runtime/debug"
	"syscall"
	"time"

	"github.com/Laisky/VPS/cmd/vpsctl/internal/ops"
)

func usage() {
	fmt.Fprintln(os.Stderr, "vpsctl <version|configure|image-evidence|list|validate|status|health|worker-idle|storage|snapshot|verify-runtime|oneapi-preflight|metube-preflight|metube-idle|python-ramjet-preflight|data-preflight|accounting-preflight|plan|stage|pin|release|rollback|recovery-clear|backup-verify|accounting-restore-check> [flags]; mutating operations default to plan-only; use --apply explicitly")
}
func out(v any) error {
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	return enc.Encode(v)
}
func run(ctx context.Context, args []string) error {
	if len(args) == 1 && (args[0] == "--help" || args[0] == "-h") {
		usage()
		return nil
	}
	if len(args) == 0 {
		usage()
		return errors.New("missing subcommand")
	}
	cmd := args[0]
	f := flag.NewFlagSet(cmd, flag.ContinueOnError)
	f.SetOutput(io.Discard)
	var host, service, image, expected, source, rollbackRef, root, archive, hash, baseline, imageSource, planPath, priorImageSource, targetHost, evidencePath string
	var apply, secret, resolved, rollbackCompatible, captureCurrent bool
	var budget uint64
	f.StringVar(&root, "root", "", "trusted canonical VPS checkout (default local configuration or current directory)")
	switch cmd {
	case "version":
	case "configure":
		f.StringVar(&host, "host", "", "canonical host")
		f.StringVar(&source, "expected-source", "", "exact reviewed VPS Git revision")
		f.BoolVar(&apply, "apply", false, "save owner-private canonical root configuration")
	case "image-evidence":
		f.StringVar(&host, "host", "", "local qualification host")
		f.StringVar(&targetHost, "target-host", "", "intended target host")
		f.StringVar(&service, "service", "", "intended service")
		f.StringVar(&image, "image", "", "already-local immutable candidate repository digest")
		f.StringVar(&imageSource, "image-source", "", "expected exact OCI source revision")
	case "list":
		f.StringVar(&host, "host", "", "optional host filter")
	case "validate":
		f.StringVar(&host, "host", "", "canonical host")
		f.BoolVar(&secret, "vault", false, "check resolved config quietly on selected host")
	case "status", "health", "worker-idle":
		f.StringVar(&host, "host", "", "canonical host")
		f.StringVar(&service, "service", "", "optional exact service")
	case "snapshot":
		f.StringVar(&host, "host", "", "canonical host")
		f.StringVar(&source, "expected-source", "", "complete reviewed VPS Git revision")
	case "verify-runtime":
		f.StringVar(&host, "host", "", "canonical host")
		f.StringVar(&service, "service", "", "exact service")
		f.StringVar(&baseline, "baseline", "", "prior host snapshot file")
		f.StringVar(&expected, "expected-current", "", "complete prior image config ID sha256")
		f.StringVar(&source, "expected-source", "", "complete reviewed VPS Git revision")
		f.StringVar(&image, "image", "", "complete immutable image repository digest")
		f.StringVar(&imageSource, "image-source", "", "expected OCI source revision for application images")
	case "data-preflight":
		f.StringVar(&host, "host", "", "canonical host")
		f.StringVar(&service, "service", "", "qualified data service")
		f.StringVar(&source, "expected-source", "", "exact reviewed VPS Git revision")
	case "metube-idle":
		f.StringVar(&source, "expected-source", "", "exact reviewed VPS Git revision")
		f.StringVar(&imageSource, "image-source", "", "exact reviewed MeTube observer source revision")
	case "metube-preflight", "accounting-preflight", "python-ramjet-preflight":
		f.StringVar(&source, "expected-source", "", "exact reviewed VPS Git revision")
	case "oneapi-preflight":
		f.StringVar(&planPath, "plan", "", "previously emitted exact OneAPI release plan JSON")
		f.StringVar(&imageSource, "image-source", "", "complete reviewed OneAPI OCI source revision")
		f.BoolVar(&secret, "vault", false, "run the existing vault-native telemetry preflight")
		f.BoolVar(&resolved, "resolved", false, "internal resolved process; no activation")
	case "storage":
		f.StringVar(&host, "host", "", "canonical host")
		f.Uint64Var(&budget, "image-budget-bytes", 0, "verified uncompressed allocation to check")
	case "plan", "stage", "release":
		f.StringVar(&host, "host", "", "canonical host")
		f.StringVar(&service, "service", "", "exact service")
		f.StringVar(&image, "image", "", "immutable repository@sha256 digest")
		f.Uint64Var(&budget, "image-budget-bytes", 0, "verified maximum uncompressed image allocation")
		f.StringVar(&evidencePath, "image-evidence", "", "reviewed owner-private cumulative image measurement JSON")
		if cmd != "stage" {
			f.StringVar(&expected, "expected-current", "", "complete current image config ID sha256")
			f.StringVar(&source, "expected-source", "", "complete reviewed VPS Git revision")
			f.StringVar(&imageSource, "image-source", "", "complete reviewed app OCI source revision (qualified application)")
			f.StringVar(&priorImageSource, "expected-image-source", "", "exact prior app OCI source revision")
			f.BoolVar(&rollbackCompatible, "rollback-compatible", false, "reviewed schema/data compatibility for image-only rollback")
		}
		if cmd == "plan" {
			f.BoolVar(&captureCurrent, "capture-current", false, "capture exact current live image and OCI source instead of retyping")
		}
		if cmd == "release" {
			f.StringVar(&planPath, "plan", "", "previously emitted release plan JSON")
			f.BoolVar(&resolved, "resolved", false, "internal resolved application process")
		}
		if cmd != "plan" {
			f.BoolVar(&apply, "apply", false, "perform operation after preflight")
		}
	case "pin", "rollback", "recovery-clear":
		f.StringVar(&host, "host", "", "canonical host")
		f.StringVar(&service, "service", "", "exact service")
		f.StringVar(&expected, "expected-current", "", "complete current image config ID sha256")
		f.StringVar(&source, "expected-source", "", "complete reviewed VPS Git revision")
		if cmd == "rollback" {
			f.StringVar(&planPath, "plan", "", "previously emitted rollback plan JSON")
			f.BoolVar(&resolved, "resolved", false, "internal resolved application process")
			f.StringVar(&rollbackRef, "rollback-ref", "", "exact retained local rollback reference")
		}
		if cmd == "recovery-clear" {
			f.BoolVar(&resolved, "resolved", false, "internal resolved application process")
		}
		f.BoolVar(&apply, "apply", false, "explicitly perform checked operation")
	case "accounting-restore-check":
		f.StringVar(&archive, "archive", "", "owner-private local encrypted .age archive")
		f.StringVar(&hash, "sha256", "", "exact ciphertext digest")
		f.StringVar(&expected, "expected-fingerprint", "", "independently captured quiescent source fingerprint (optional)")
		f.BoolVar(&apply, "apply", false, "create isolated Dev fixture; passphrase via stdin")
	case "backup-verify":
		f.StringVar(&archive, "archive", "", "existing encrypted local recovery artifact")
		f.StringVar(&hash, "sha256", "", "known exact ciphertext digest (hex)")
	default:
		usage()
		return errors.New("unknown subcommand")
	}
	if len(args) == 2 && (args[1] == "--help" || args[1] == "-h") {
		f.SetOutput(os.Stderr)
		f.PrintDefaults()
		return nil
	}
	if err := f.Parse(args[1:]); err != nil || f.NArg() != 0 {
		return errors.New("invalid flags or extra positional arguments")
	}
	if cmd == "version" {
		if root != "" {
			return errors.New("version does not take a root")
		}
		info, ok := debug.ReadBuildInfo()
		evidence := map[string]any{"go_version": runtime.Version(), "go_os": runtime.GOOS, "go_arch": runtime.GOARCH}
		if ok {
			for _, v := range info.Settings {
				if v.Key == "vcs.revision" || v.Key == "vcs.modified" {
					evidence[v.Key] = v.Value
				}
			}
		}
		return out(evidence)
	}
	if cmd == "configure" && root == "" {
		return errors.New("configure requires an explicit canonical root")
	}
	if root == "" {
		root = "."
		if cmd != "list" && cmd != "backup-verify" {
			cfg, found, err := ops.LoadLocalConfig()
			if err != nil {
				return err
			}
			if found {
				if host != "" && host != cfg.Host {
					return errors.New("configured host differs; select exact --root explicitly")
				}
				root = cfg.Root
			}
		}
	}
	abs, err := filepath.Abs(root)
	if err != nil {
		return errors.New("invalid root")
	}
	e := ops.NewEngine(abs)
	if planPath != "" && (cmd == "release" || cmd == "rollback") {
		mixed := false
		f.Visit(func(flag *flag.Flag) {
			if flag.Name != "plan" && flag.Name != "apply" && flag.Name != "root" && flag.Name != "resolved" {
				mixed = true
			}
		})
		if mixed {
			return errors.New("plan file cannot be combined with individual release flags")
		}
		p, err := ops.ReadPlan(planPath, cmd == "rollback")
		if err != nil {
			return err
		}
		if !apply {
			return out(p)
		}
		var result ops.ReleaseResult
		if resolved {
			if cmd == "rollback" {
				result, err = e.ResolvedApplicationRollback(ctx, p)
			} else {
				result, err = e.ResolvedApplicationRelease(ctx, p)
			}
		} else if cmd == "rollback" {
			result, err = e.Rollback(ctx, p, ops.Probe)
		} else {
			result, err = e.Release(ctx, p, ops.Probe)
		}
		if outputErr := out(result); outputErr != nil {
			return outputErr
		}
		return err
	}
	if evidencePath != "" {
		if budget != 0 {
			return errors.New("choose manual image budget or measured image evidence")
		}
		t, err := ops.FindTarget(host, service)
		if err != nil {
			return err
		}
		ev, err := ops.ReadImageEvidence(evidencePath, t, image, imageSource)
		if err != nil {
			return err
		}
		budget = ev.CumulativeBytes
		image = ev.Image
	}
	switch cmd {
	case "image-evidence":
		t, err := ops.FindTarget(targetHost, service)
		if err != nil {
			return err
		}
		report, err := e.MeasureImage(ctx, host, t, image, imageSource)
		if err != nil {
			return err
		}
		return out(report)
	case "configure":
		cfg, err := e.ConfigureLocal(ctx, host, source, apply)
		if err != nil {
			return err
		}
		return out(map[string]any{"host": cfg.Host, "root": cfg.Root, "configured": apply})
	case "list":
		if host != "" && !ops.ValidHost(host) {
			return errors.New("unknown host")
		}
		res := []ops.Target{}
		for _, t := range ops.Targets {
			if host == "" || host == t.Host {
				res = append(res, t)
			}
		}
		return out(res)
	case "validate":
		if err := e.Validate(ctx, host, secret); err != nil {
			return err
		}
		return out(map[string]any{"host": host, "vault_preflight": secret, "valid": true})
	case "status":
		list, err := e.Status(ctx, host, service)
		if err != nil {
			return err
		}
		return out(list)
	case "health":
		list, err := e.Health(ctx, host, service, ops.Probe)
		if outputErr := out(list); outputErr != nil {
			return outputErr
		}
		return err
	case "worker-idle":
		t, err := ops.FindTarget(host, service)
		if err != nil {
			return err
		}
		report, err := e.WorkerIdle(ctx, t)
		if outputErr := out(report); outputErr != nil {
			return outputErr
		}
		return err
	case "storage":
		report, err := e.Storage(ctx, host, budget)
		if outputErr := out(report); outputErr != nil {
			return outputErr
		}
		return err
	case "snapshot":
		s, err := e.Capture(ctx, host, source)
		if err != nil {
			return err
		}
		return out(s)
	case "verify-runtime":
		t, err := ops.FindTarget(host, service)
		if err != nil {
			return err
		}
		before, err := ops.ReadSnapshot(baseline)
		if err != nil {
			return err
		}
		report, err := e.VerifyRuntime(ctx, t, before, expected, source, image, imageSource, ops.Probe)
		if outputErr := out(report); outputErr != nil {
			return outputErr
		}
		return err
	case "accounting-preflight":
		report, err := e.AccountingPreflight(ctx, source, ops.Probe)
		if outputErr := out(report); outputErr != nil {
			return outputErr
		}
		return err
	case "data-preflight":
		t, err := ops.FindTarget(host, service)
		if err != nil {
			return err
		}
		report, err := e.DataPreflight(ctx, t, source, ops.Probe)
		if outputErr := out(report); outputErr != nil {
			return outputErr
		}
		return err
	case "python-ramjet-preflight":
		report, err := e.PythonRamjetPreflight(ctx, source, ops.Probe)
		if outputErr := out(report); outputErr != nil {
			return outputErr
		}
		return err
	case "metube-idle":
		report, err := e.MeTubeIdle(ctx, source, imageSource, ops.Probe)
		if outputErr := out(report); outputErr != nil {
			return outputErr
		}
		return err
	case "metube-preflight":
		report, err := e.MeTubePreflight(ctx, source, ops.Probe)
		if outputErr := out(report); outputErr != nil {
			return outputErr
		}
		return err
	case "oneapi-preflight":
		if secret && resolved {
			return errors.New("choose vault preflight or internal resolved process, not both")
		}
		p, err := ops.ReadPlan(planPath, false)
		if err != nil {
			return err
		}
		if imageSource == "" {
			imageSource = p.ImageSource
		}
		var report ops.OneAPIPreflightEvidence
		if resolved {
			report, err = e.OneAPIResolvedPreflight(ctx, p, imageSource)
		} else if secret {
			report, err = e.RunOneAPIPreflight(ctx, p, imageSource)
		} else {
			report, err = ops.OneAPIPreflightPlan(p, imageSource)
		}
		if outputErr := out(report); outputErr != nil {
			return outputErr
		}
		return err
	case "stage":
		t, err := ops.FindTarget(host, service)
		if err != nil {
			return err
		}
		if err = ops.ValidateImage(t, image); err != nil {
			return err
		}
		if budget == 0 {
			return errors.New("verified uncompressed image allocation budget required")
		}
		if !apply {
			return out(map[string]any{"mode": "plan", "target": t.Key(), "image": image, "image_budget_bytes": budget})
		}
		config, err := e.Stage(ctx, t, image, budget, true)
		if err != nil {
			return err
		}
		return out(map[string]any{"target": t.Key(), "image_config_id": config, "staged": true})
	case "plan", "release":
		t, err := ops.FindTarget(host, service)
		if err != nil {
			return err
		}
		if captureCurrent {
			if expected != "" || priorImageSource != "" {
				return errors.New("capture-current cannot be combined with explicit prior image fields")
			}
			p, err := e.CapturePlan(ctx, t, image, source, imageSource, budget, rollbackCompatible)
			if err != nil {
				return err
			}
			return out(p)
		}
		p, err := ops.Plan(t, image, expected, budget, source, imageSource)
		if err == nil {
			p, err = ops.ConfigureApplicationCompatibility(p, priorImageSource, rollbackCompatible)
		}
		if err != nil {
			return err
		}
		if cmd == "plan" || !apply {
			return out(p)
		}
		var res ops.ReleaseResult
		if resolved {
			return errors.New("internal resolved release requires validated plan file")
		}
		res, err = e.Release(ctx, p, ops.Probe)
		if outputErr := out(res); outputErr != nil {
			return outputErr
		}
		return err
	case "pin", "rollback", "recovery-clear":
		t, err := ops.FindTarget(host, service)
		if err != nil {
			return err
		}
		if cmd == "rollback" {
			p, err := ops.PlanRollback(t, rollbackRef, expected, source)
			if err != nil {
				return err
			}
			if !apply {
				return out(p)
			}
			if resolved {
				return errors.New("internal resolved rollback requires validated plan file")
			}
			r, err := e.Rollback(ctx, p, ops.Probe)
			if outputErr := out(r); outputErr != nil {
				return outputErr
			}
			return err
		}
		if !ops.IsDigest(expected) {
			return errors.New("expected-current must be exact config ID")
		}
		if len(source) != 40 {
			return errors.New("expected-source must be reviewed source revision")
		}
		if !apply {
			return out(map[string]any{"mode": "plan", "operation": cmd, "target": t.Key(), "expected_current": expected, "expected_source": source})
		}
		if cmd == "pin" {
			pin, err := e.Pin(ctx, t, expected, source)
			if err != nil {
				return err
			}
			return out(pin)
		}
		if resolved {
			err = e.ResolvedApplicationRecoveryClear(ctx, t, expected, source)
		} else {
			err = e.RecoveryClear(ctx, t, expected, source, ops.Probe)
		}
		if err != nil {
			return err
		}
		return out(map[string]any{"target": t.Key(), "recovery_cleared": true})
	case "accounting-restore-check":
		var pass []byte
		if apply {
			var err error
			pass, err = io.ReadAll(io.LimitReader(os.Stdin, 1025))
			if err != nil || len(pass) > 1024 {
				clear(pass)
				return errors.New("bounded passphrase stdin required")
			}
			defer clear(pass)
			if len(pass) > 0 && pass[len(pass)-1] == '\n' {
				pass = pass[:len(pass)-1]
			}
		}
		report, err := e.AccountingRestoreCheck(ctx, archive, hash, expected, pass, apply)
		if outputErr := out(report); outputErr != nil {
			return outputErr
		}
		return err
	case "backup-verify":
		return verifyBackup(archive, hash)
	}
	return errors.New("unreachable subcommand")
}
func verifyBackup(path, expected string) error {
	if len(expected) != 64 {
		return errors.New("exact ciphertext SHA-256 required")
	}
	if _, err := hex.DecodeString(expected); err != nil {
		return errors.New("invalid ciphertext digest")
	}
	if filepath.Ext(path) != ".age" {
		return errors.New("expected encrypted .age recovery artifact")
	}
	st, err := os.Lstat(path)
	if err != nil || !st.Mode().IsRegular() {
		return errors.New("backup must be regular non-symlink file")
	}
	f, err := os.Open(path)
	if err != nil {
		return errors.New("cannot open specified artifact")
	}
	defer f.Close()
	opened, err := f.Stat()
	if err != nil || !os.SameFile(st, opened) {
		return errors.New("artifact changed before verification")
	}
	h := sha256.New()
	n, err := io.Copy(h, f)
	if err != nil {
		return errors.New("ciphertext hash failed")
	}
	after, err := f.Stat()
	if err != nil || n != st.Size() || after.Size() != st.Size() || !after.ModTime().Equal(st.ModTime()) {
		return errors.New("artifact changed during verification")
	}
	if hex.EncodeToString(h.Sum(nil)) != expected {
		return errors.New("ciphertext digest mismatch")
	}
	return out(map[string]any{"ciphertext_sha256_verified": true, "bytes": n, "restore_verified": false})
}
func main() {
	signalCtx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	ctx, cancel := context.WithTimeout(signalCtx, 15*time.Minute)
	defer cancel()
	if err := run(ctx, os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, "vpsctl:", err)
		os.Exit(1)
	}
}
