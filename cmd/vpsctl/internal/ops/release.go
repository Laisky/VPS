package ops

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"
)

type ReleasePlan struct {
	Target          Target   `json:"target"`
	Image           string   `json:"image,omitempty"`
	ExpectedCurrent string   `json:"expected_current"`
	ExpectedSource  string   `json:"expected_source,omitempty"`
	BudgetBytes     uint64   `json:"image_budget_bytes,omitempty"`
	RollbackRef     string   `json:"rollback_ref,omitempty"`
	Steps           []string `json:"steps"`
	ApplySupported  bool     `json:"apply_supported"`
	Workflow        string   `json:"workflow"`
	RequiredGates   []string `json:"required_gates"`
}

func validRevision(s string) bool   { return regexp.MustCompile(`^[0-9a-f]{40}$`).MatchString(s) }
func validConfigHash(s string) bool { return regexp.MustCompile(`^[0-9a-f]{64}$`).MatchString(s) }
func validOriginalRef(t Target, ref string) bool {
	if ValidateImage(t, ref) == nil {
		return true
	}
	if _, err := rollbackID(t, ref); err == nil {
		return true
	}
	return strings.HasPrefix(ref, t.Repository+":") && regexp.MustCompile(`^[a-zA-Z0-9_.-]+$`).MatchString(strings.TrimPrefix(ref, t.Repository+":"))
}
func supportsActivation(t Target) bool {
	_, ok := staticProfile(t)
	return ok
}

func Plan(t Target, ref, expected string, budget uint64, source ...string) (ReleasePlan, error) {
	if err := ValidateImage(t, ref); err != nil {
		return ReleasePlan{}, err
	}
	if !IsDigest(expected) {
		return ReleasePlan{}, errors.New("expected-current must be complete image config sha256")
	}
	if budget == 0 {
		return ReleasePlan{}, errors.New("verified uncompressed image allocation budget required")
	}
	workflow, gates := releaseContract(t)
	p := ReleasePlan{Target: t, Image: ref, ExpectedCurrent: expected, BudgetBytes: budget, ApplySupported: supportsActivation(t), Workflow: workflow, RequiredGates: gates, Steps: []string{
		"verify exact reviewed clean VPS source, local Docker daemon and host lock",
		"require reviewed canonical immutable image pin; validate typed stateless model and actual previous compose config hash",
		"verify exact healthy target, storage mount reserve, stage immutable architecture-matching image",
		"retain previous exact local image and configuration receipt; persist recovery guard",
		"recreate selected service only; verify exact image/config, native and public health and sibling parity",
		"if failed, restore previous exact local image; retain recovery guard until canonical pin is restored",
	}}
	if len(source) > 0 && source[0] != "" {
		if !validRevision(source[0]) {
			return ReleasePlan{}, errors.New("expected-source must be complete reviewed Git revision")
		}
		p.ExpectedSource = source[0]
	}
	if !p.ApplySupported {
		p.Steps = []string{"review source/CI and immutable image identity", "validate exact host and candidate; stage separately within disk budget", "use existing specialized release and rollback contract; generic apply refused", "verify target readiness and unchanged siblings"}
	}
	return p, nil
}
func PlanRollback(t Target, ref, expected, source string) (ReleasePlan, error) {
	id, err := rollbackID(t, ref)
	if err != nil {
		return ReleasePlan{}, err
	}
	if !IsDigest(expected) || !validRevision(source) {
		return ReleasePlan{}, errors.New("rollback requires full current config ID and reviewed source revision")
	}
	if id == expected {
		return ReleasePlan{}, errors.New("rollback ref equals expected current image")
	}
	workflow, gates := releaseContract(t)
	return ReleasePlan{Target: t, ExpectedCurrent: expected, ExpectedSource: source, RollbackRef: ref, ApplySupported: supportsActivation(t), Workflow: workflow, RequiredGates: gates, Steps: []string{
		"verify prior local pin receipt and current canonical settings against former compose config hash",
		"restore exact previously retained image without registry pull; verify direct/public health and siblings",
		"retain durable recovery guard until reviewed canonical pin is restored",
	}}, nil
}

type ReleaseResult struct {
	Image           string `json:"image_config_id"`
	Previous        string `json:"previous_config_id"`
	RollbackRef     string `json:"rollback_ref"`
	Accepted        bool   `json:"accepted"`
	RolledBack      bool   `json:"rolled_back"`
	RecoveryPending bool   `json:"recovery_pending"`
}

func writeOverlay(t Target, ref string) (string, func(), error) {
	dir, err := os.MkdirTemp("", "vpsctl-image-")
	if err != nil {
		return "", nil, err
	}
	path := filepath.Join(dir, "image.json")
	clean := func() { _ = os.Remove(path); _ = os.Remove(dir) }
	raw, err := json.Marshal(map[string]any{"services": map[string]any{t.Service: map[string]string{"image": ref}}})
	if err != nil {
		clean()
		return "", nil, err
	}
	if err = os.WriteFile(path, raw, 0600); err != nil {
		clean()
		return "", nil, err
	}
	return path, clean, nil
}

// broadcastModel proves the canonical selected service is the documented
// upstream public stateless site. No rendered secret environment is requested.
func (e Engine) staticModel(ctx context.Context, t Target) (string, error) {
	profile, ok := staticProfile(t)
	if !ok {
		return "", errors.New("profile not qualified")
	}
	raw, err := e.Runner.Run(ctx, false, "docker", "compose", "-p", "vps", "--project-directory", e.Root, "-f", "compose/b1.yml", "config", "--no-interpolate", "--no-env-resolution", "--format", "json", t.Service)
	if err != nil {
		return "", err
	}
	var m struct {
		Name     string
		Services map[string]map[string]json.RawMessage
		Networks map[string]struct{ Name string }
	}
	if json.Unmarshal(raw, &m) != nil || m.Name != "vps" || len(m.Services) != 1 || m.Networks["default"].Name != "vps_default" {
		return "", errors.New("selected compose project not verified")
	}
	model := m.Services[t.Service]
	allowed := map[string]bool{"image": true, "logging": true, "networks": true, "ports": true, "restart": true, "sysctls": true}
	if profile.envFile != "" {
		allowed["env_file"] = true
	}
	if profile.dns {
		allowed["dns"] = true
	}
	for key := range model {
		if !allowed[key] {
			return "", errors.New("stateless canonical model contains an unqualified setting")
		}
	}
	var image, restart string
	var ports []struct {
		HostIP    string `json:"host_ip"`
		Published string
		Target    int
		Protocol  string
		Mode      string
	}
	var envFiles []struct {
		Path     string
		Required bool
	}
	var dns []string
	var networks map[string]json.RawMessage
	var sysctls map[string]string
	var logging struct {
		Driver  string
		Options map[string]string
	}
	if json.Unmarshal(model["image"], &image) != nil || ValidateImage(t, image) != nil ||
		json.Unmarshal(model["restart"], &restart) != nil || restart != profile.restart ||
		json.Unmarshal(model["ports"], &ports) != nil || len(ports) != 1 ||
		ports[0].HostIP != "100.122.41.16" || ports[0].Published != profile.published || ports[0].Target != profile.containerPort || ports[0].Protocol != "tcp" || ports[0].Mode != "ingress" ||
		json.Unmarshal(model["networks"], &networks) != nil || len(networks) != 1 || string(networks["default"]) != "null" ||
		json.Unmarshal(model["sysctls"], &sysctls) != nil || len(sysctls) != 1 || sysctls["net.mptcp.enabled"] != "0" ||
		json.Unmarshal(model["logging"], &logging) != nil || logging.Driver != "json-file" || len(logging.Options) != 1 || logging.Options["max-size"] != "50m" {
		return "", errors.New("canonical immutable pin or stateless model not verified")
	}
	if profile.envFile != "" {
		if json.Unmarshal(model["env_file"], &envFiles) != nil || len(envFiles) != 1 || !envFiles[0].Required ||
			envFiles[0].Path != filepath.Join(e.Root, profile.envFile) {
			return "", errors.New("checked-in public runtime envfile not verified")
		}
		st, err := os.Lstat(envFiles[0].Path)
		if err != nil || !st.Mode().IsRegular() {
			return "", errors.New("checked-in public runtime envfile not verified")
		}
	}
	if profile.dns && (json.Unmarshal(model["dns"], &dns) != nil || len(dns) != 2 || dns[0] != "1.1.1.1" || dns[1] != "8.8.8.8") {
		return "", errors.New("stateless DNS settings not verified")
	}
	return image, nil
}
func (e Engine) modelHash(ctx context.Context, t Target, overlay string) (string, error) {
	var overlays []string
	if overlay != "" {
		overlays = []string{overlay}
	}
	raw, err := e.vaultCompose(ctx, false, t.Host, overlays, "config", "--hash", t.Service)
	if err != nil {
		return "", err
	}
	parts := strings.Fields(string(raw))
	if len(parts) != 2 || parts[0] != t.Service || !validConfigHash(parts[1]) {
		return "", errors.New("selected compose config hash not verified")
	}
	return parts[1], nil
}
func (e Engine) checkPriorModel(ctx context.Context, t Target, ref, expectedHash string) error {
	if !validOriginalRef(t, ref) || !validConfigHash(expectedHash) {
		return errors.New("actual prior image reference/config proof missing")
	}
	overlay, clean, err := writeOverlay(t, ref)
	if err != nil {
		return err
	}
	defer clean()
	hash, err := e.modelHash(ctx, t, overlay)
	if err != nil || hash != expectedHash {
		return errors.New("actual prior compose config differs from canonical image-only model")
	}
	return nil
}
func (e Engine) verifySource(ctx context.Context, t Target, expected string) error {
	if !validRevision(expected) {
		return errors.New("apply requires --expected-source exact reviewed VPS revision")
	}
	if err := e.checkHost(t.Host); err != nil {
		return err
	}
	if err := e.proveCanonical(ctx); err != nil {
		return err
	}
	revision, err := e.sourceRevision(ctx)
	if err != nil || revision != expected {
		return errors.New("canonical checkout does not match reviewed source revision")
	}
	marker, err := os.ReadFile(filepath.Join(e.Root, "scripts/vps-compose"))
	if err != nil || !strings.Contains(string(marker), "VPSCTL_HOST_LOCK_PROTOCOL_V1") {
		return errors.New("canonical launcher lacks shared lock and recovery protocol")
	}
	return nil
}
func (e Engine) activate(ctx context.Context, t Target, overlay string) error {
	var overlays []string
	if overlay != "" {
		overlays = []string{overlay}
	}
	_, err := e.vaultCompose(ctx, true, t.Host, overlays, "up", "-d", "--no-deps", "--no-build", "--pull", "never", "--force-recreate", t.Service)
	return err
}
func healthy(c Container) bool {
	return c.State == "running" && c.Restarts == 0 && (c.Health == "" || c.Health == "healthy")
}
func (e Engine) checkProbe(ctx context.Context, t Target, c Container, probe func(context.Context, string) error) error {
	profile, ok := staticProfile(t)
	if !ok || !healthy(c) || c.NativePort != "100.122.41.16:"+profile.published || probe(ctx, t.Probe) != nil || probe(ctx, profile.public) != nil {
		return errors.New("native/public target acceptance failed")
	}
	return nil
}
func (e Engine) ready(ctx context.Context, t Target, expected, expectedHash string, probe func(context.Context, string) error) (Container, error) {
	var prev Container
	count := 0
	for i := 0; i < 30; i++ {
		states, err := e.Snap(ctx)
		if err == nil {
			c, err := TargetContainer(states, t)
			if err == nil && c.Image == expected && c.ConfigHash == expectedHash && e.checkProbe(ctx, t, c, probe) == nil {
				if c == prev {
					count++
				} else {
					prev = c
					count = 1
				}
				if count >= 2 {
					return c, nil
				}
			} else {
				count = 0
				prev = Container{}
			}
		} else {
			count = 0
			prev = Container{}
		}
		if err = e.Wait(ctx, 2*time.Second); err != nil {
			return Container{}, err
		}
	}
	return Container{}, errors.New("target failed stable native/public readiness")
}
func (e Engine) pinLocked(ctx context.Context, t Target, old Container, source string) (PinReceipt, error) {
	pin := PinReceipt{Target: t.Key(), ConfigID: old.Image, OriginalRef: old.ImageRef, ConfigHash: old.ConfigHash, Source: source, Ref: rollbackRef(t, old.Image)}
	if !IsDigest(old.Image) || !validConfigHash(old.ConfigHash) || !validOriginalRef(t, old.ImageRef) {
		return PinReceipt{}, errors.New("current image/config identity unavailable")
	}
	if meta, err := e.image(ctx, old.Image); err != nil || meta.ID != old.Image {
		return PinReceipt{}, errors.New("previous local image not verified")
	}
	// Never reassign a pre-existing rollback tag to another image.
	raw, err := e.Runner.Run(ctx, false, "docker", "image", "ls", "--filter", "reference="+pin.Ref, "--format", "{{.ID}}", "--no-trunc")
	if err != nil {
		return PinReceipt{}, err
	}
	found := strings.Fields(string(raw))
	if len(found) > 1 || len(found) == 1 && found[0] != old.Image {
		return PinReceipt{}, errors.New("rollback tag collision")
	}
	if len(found) == 0 {
		if _, err = e.Runner.Run(ctx, true, "docker", "tag", old.Image, pin.Ref); err != nil {
			return PinReceipt{}, err
		}
	}
	meta, err := e.image(ctx, pin.Ref)
	if err != nil || meta.ID != old.Image {
		return PinReceipt{}, errors.New("rollback local image pin not verified")
	}
	if err = e.stateReady(t.Host); err != nil {
		return PinReceipt{}, err
	}
	path := e.pinPath(t, old.Image)
	if prior, err := e.loadPin(t, pin.Ref); err == nil {
		if prior.ConfigHash != pin.ConfigHash || prior.OriginalRef != pin.OriginalRef {
			// Retaining the same image under different configuration is not the same rollback.
			return PinReceipt{}, errors.New("prior image already pinned with different compose configuration")
		}
		return prior, nil
	}
	if _, err = os.Lstat(path); !os.IsNotExist(err) {
		return PinReceipt{}, errors.New("existing rollback receipt is invalid")
	}
	if err = atomicJSON(path, pin); err != nil {
		return PinReceipt{}, err
	}
	return pin, nil
}
func (e Engine) Pin(ctx context.Context, t Target, expected, source string) (PinReceipt, error) {
	if canonical, err := FindTarget(t.Host, t.Service); err != nil || canonical != t {
		return PinReceipt{}, errors.New("target profile mismatch")
	}
	if !IsDigest(expected) {
		return PinReceipt{}, errors.New("expected-current required")
	}
	if err := e.verifySource(ctx, t, source); err != nil {
		return PinReceipt{}, err
	}
	unlock, err := e.Lock(t.Host)
	if err != nil {
		return PinReceipt{}, err
	}
	defer unlock()
	if err = e.noRecovery(t.Host); err != nil {
		return PinReceipt{}, err
	}
	if _, err = e.dockerStorage(ctx, t.Host); err != nil {
		return PinReceipt{}, err
	}
	before, err := e.Snap(ctx)
	if err != nil {
		return PinReceipt{}, err
	}
	old, err := TargetContainer(before, t)
	if err != nil || old.Image != expected {
		return PinReceipt{}, errors.New("current target differs from expected")
	}
	pin, err := e.pinLocked(ctx, t, old, source)
	if err != nil {
		return PinReceipt{}, err
	}
	after, err := e.Snap(ctx)
	if err != nil || !SiblingsUnchanged(before, after, "", "") {
		return PinReceipt{}, errors.New("container state drift during pin")
	}
	return pin, nil
}
func (e Engine) quiescent(ctx context.Context) error {
	a, err := e.Snap(ctx)
	if err != nil {
		return err
	}
	if err = e.Wait(ctx, 2*time.Second); err != nil {
		return err
	}
	b, err := e.Snap(ctx)
	if err != nil || !SiblingsUnchanged(a, b, "", "") {
		return errors.New("Docker state not quiescent; leave recovery guard")
	}
	return nil
}

// Release executes only typed, checked-in immutable stateless site profiles.
// Other services keep the existing specialized workflow until a separate adapter is qualified.
func (e Engine) Release(ctx context.Context, p ReleasePlan, probe func(context.Context, string) error) (res ReleaseResult, err error) {
	t, err := FindTarget(p.Target.Host, p.Target.Service)
	if err != nil || t != p.Target {
		return res, errors.New("target profile mismatch")
	}
	checked, err := Plan(t, p.Image, p.ExpectedCurrent, p.BudgetBytes, p.ExpectedSource)
	if err != nil {
		return res, err
	}
	if !checked.ApplySupported {
		return res, errors.New("generic release refused: application-specific workflow required")
	}
	if err = e.verifySource(ctx, t, p.ExpectedSource); err != nil {
		return res, err
	}
	unlock, err := e.Lock(t.Host)
	if err != nil {
		return res, err
	}
	defer unlock()
	if err = e.noRecovery(t.Host); err != nil {
		return res, err
	}
	canonical, err := e.staticModel(ctx, t)
	if err != nil || canonical != p.Image {
		return res, errors.New("reviewed canonical image pin must equal candidate")
	}
	before, err := e.Snap(ctx)
	if err != nil {
		return res, err
	}
	old, err := TargetContainer(before, t)
	if err != nil || old.Image != p.ExpectedCurrent || e.checkProbe(ctx, t, old, probe) != nil {
		return res, errors.New("current target does not match healthy expected baseline")
	}
	if err = e.checkPriorModel(ctx, t, old.ImageRef, old.ConfigHash); err != nil {
		return res, err
	}
	candidateHash, err := e.modelHash(ctx, t, "")
	if err != nil {
		return res, err
	}
	res.Previous = old.Image
	id, err := e.stageLocked(ctx, t, p.Image, p.BudgetBytes)
	if err != nil {
		return res, err
	}
	res.Image = id
	staged, err := e.Snap(ctx)
	if err != nil || !SiblingsUnchanged(before, staged, "", "") {
		return res, errors.New("container baseline drifted before apply")
	}
	if id == old.Image && candidateHash == old.ConfigHash {
		res.Accepted = true
		return res, nil
	}
	pin, err := e.pinLocked(ctx, t, old, p.ExpectedSource)
	if err != nil {
		return res, err
	}
	res.RollbackRef = pin.Ref
	if err = e.verifySource(ctx, t, p.ExpectedSource); err != nil {
		return res, err
	}
	staged, err = e.Snap(ctx)
	if err != nil || !SiblingsUnchanged(before, staged, "", "") {
		return res, errors.New("container baseline drifted immediately before apply")
	}
	r := Recovery{Target: t.Key(), Source: p.ExpectedSource, Candidate: p.Image, Phase: "applying", Previous: pin}
	if err = atomicJSON(e.recoveryPath(t.Host), r); err != nil {
		return res, err
	}
	res.RecoveryPending = true
	err = e.activate(ctx, t, "")
	if err == nil {
		var current Container
		current, err = e.ready(ctx, t, id, candidateHash, probe)
		if err == nil {
			var after map[string]Container
			after, err = e.Snap(ctx)
			if err == nil && (!SiblingsUnchanged(before, after, old.ID, current.ID) || after[current.ID] != current) {
				err = errors.New("sibling or target state drifted")
			}
		}
	}
	if err == nil {
		if err = e.verifySource(ctx, t, p.ExpectedSource); err != nil {
			return res, errors.New("canonical source changed after activation; leave recovery guard")
		}
		if err = e.clearRecovery(t.Host); err != nil {
			return res, err
		}
		res.Accepted = true
		res.RecoveryPending = false
		return res, nil
	}
	// Cancellation may leave a daemon-side operation in flight. The durable
	// guard blocks subsequent launcher mutations; explicit recovery is required.
	if ctx.Err() != nil {
		return res, errors.New("release interrupted; recovery guard and prior image retained")
	}
	rbctx, cancel := context.WithTimeout(context.Background(), 3*time.Minute)
	defer cancel()
	if e.verifySource(rbctx, t, p.ExpectedSource) != nil || e.quiescent(rbctx) != nil {
		return res, errors.New("release failed; recovery guard retained for operator")
	}
	after, rbErr := e.restore(rbctx, t, pin, r, probe)
	if rbErr != nil {
		return res, errors.New("release failed; rollback requires operator recovery")
	}
	res.RolledBack = true
	states, rbErr := e.Snap(rbctx)
	if rbErr != nil || !SiblingsUnchanged(before, states, old.ID, after.ID) {
		return res, errors.New("prior image restored; unrelated state drift requires inspection")
	}
	return res, errors.New("release failed; previous image restored; canonical pin must be reviewed before clearing recovery")
}
func (e Engine) restore(ctx context.Context, t Target, pin PinReceipt, r Recovery, probe func(context.Context, string) error) (Container, error) {
	meta, err := e.image(ctx, pin.Ref)
	if err != nil || meta.ID != pin.ConfigID {
		return Container{}, errors.New("retained prior image unavailable")
	}
	if err = e.checkPriorModel(ctx, t, pin.OriginalRef, pin.ConfigHash); err != nil {
		return Container{}, err
	}
	overlay, clean, err := writeOverlay(t, pin.Ref)
	if err != nil {
		return Container{}, err
	}
	defer clean()
	hash, err := e.modelHash(ctx, t, overlay)
	if err != nil {
		return Container{}, err
	}
	if err = e.activate(ctx, t, overlay); err != nil {
		return Container{}, err
	}
	current, err := e.ready(ctx, t, pin.ConfigID, hash, probe)
	if err != nil {
		return Container{}, err
	}
	r.Phase = "rolled_back"
	if err = atomicJSON(e.recoveryPath(t.Host), r); err != nil {
		return Container{}, err
	}
	return current, nil
}
func (e Engine) Rollback(ctx context.Context, p ReleasePlan, probe func(context.Context, string) error) (res ReleaseResult, err error) {
	t, err := FindTarget(p.Target.Host, p.Target.Service)
	if err != nil || t != p.Target {
		return res, errors.New("target profile mismatch")
	}
	checked, err := PlanRollback(t, p.RollbackRef, p.ExpectedCurrent, p.ExpectedSource)
	if err != nil {
		return res, err
	}
	if !checked.ApplySupported {
		return res, errors.New("specialized rollback workflow required")
	}
	if err = e.verifySource(ctx, t, p.ExpectedSource); err != nil {
		return res, err
	}
	unlock, err := e.Lock(t.Host)
	if err != nil {
		return res, err
	}
	defer unlock()
	if err = e.quiescent(ctx); err != nil {
		return res, err
	}
	canonical, err := e.staticModel(ctx, t)
	if err != nil {
		return res, err
	}
	before, err := e.Snap(ctx)
	if err != nil {
		return res, err
	}
	current, err := TargetContainer(before, t)
	if err != nil || current.Image != p.ExpectedCurrent {
		return res, errors.New("rollback current config ID does not match")
	}
	if err = e.checkPriorModel(ctx, t, current.ImageRef, current.ConfigHash); err != nil {
		return res, err
	}
	pin, err := e.loadPin(t, p.RollbackRef)
	if err != nil {
		return res, err
	}
	r := Recovery{Target: t.Key(), Source: p.ExpectedSource, Candidate: canonical, Phase: "applying", Previous: pin}
	if e.noRecovery(t.Host) != nil {
		existing, err := e.recovery(t)
		if err != nil || existing.Previous != pin || existing.Source != p.ExpectedSource {
			return res, errors.New("rollback does not match existing recovery guard")
		}
		r = existing
	}
	if err = atomicJSON(e.recoveryPath(t.Host), r); err != nil {
		return res, err
	}
	res = ReleaseResult{Image: pin.ConfigID, Previous: current.Image, RollbackRef: pin.Ref, RecoveryPending: true}
	restored, err := e.restore(ctx, t, pin, r, probe)
	if err != nil {
		return res, err
	}
	states, err := e.Snap(ctx)
	if err != nil || !SiblingsUnchanged(before, states, current.ID, restored.ID) {
		return res, errors.New("rollback restored prior image, sibling drift requires inspection")
	}
	res.RolledBack = true
	res.Accepted = true
	return res, nil
}
func (e Engine) RecoveryClear(ctx context.Context, t Target, expected, source string, probe func(context.Context, string) error) error {
	if !supportsActivation(t) || !IsDigest(expected) {
		return errors.New("unqualified recovery target or expected config ID")
	}
	if err := e.verifySource(ctx, t, source); err != nil {
		return err
	}
	unlock, err := e.Lock(t.Host)
	if err != nil {
		return err
	}
	defer unlock()
	r, err := e.recovery(t)
	if err != nil || (r.Phase != "rolled_back" && r.Phase != "applying") || r.Previous.ConfigID != expected {
		return errors.New("no matching verified rollback recovery")
	}
	canonical, err := e.staticModel(ctx, t)
	if err != nil {
		return err
	}
	meta, err := e.image(ctx, canonical)
	if err != nil || meta.ID != expected {
		return errors.New("reviewed canonical pin does not restore exact prior image")
	}
	if err = e.quiescent(ctx); err != nil {
		return err
	}
	states, err := e.Snap(ctx)
	if err != nil {
		return err
	}
	current, err := TargetContainer(states, t)
	if err != nil || current.Image != expected || e.checkProbe(ctx, t, current, probe) != nil {
		return errors.New("restored runtime not healthy")
	}
	if err = e.checkPriorModel(ctx, t, current.ImageRef, current.ConfigHash); err != nil {
		return err
	}
	return e.clearRecovery(t.Host)
}
