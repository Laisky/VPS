package ops

import (
	"encoding/json"
	"errors"
	"io"
	"os"
	"regexp"
	"strings"
)

type ReleasePlan struct {
	Target             Target   `json:"target"`
	Image              string   `json:"image,omitempty"`
	ExpectedCurrent    string   `json:"expected_current"`
	PriorImageSource   string   `json:"prior_image_source_revision,omitempty"`
	RollbackCompatible bool     `json:"reviewed_rollback_compatible,omitempty"`
	ImageSource        string   `json:"image_source_revision,omitempty"`
	ExpectedSource     string   `json:"expected_source,omitempty"`
	BudgetBytes        uint64   `json:"image_budget_bytes,omitempty"`
	RollbackRef        string   `json:"rollback_ref,omitempty"`
	Steps              []string `json:"steps"`
	ApplySupported     bool     `json:"apply_supported"`
	Workflow           string   `json:"workflow"`
	RequiredGates      []string `json:"required_gates"`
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
	return ok || isCompatibleApplication(t)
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
	if len(source) > 1 && source[1] != "" {
		if !isCompatibleApplication(t) || !validRevision(source[1]) {
			return ReleasePlan{}, errors.New("image-source must be complete app source revision")
		}
		p.ImageSource = source[1]
	}
	if isCompatibleApplication(t) {
		p.ApplySupported = false
		p.Steps = []string{"verify source, host and exact current runtime; retain shared lock", "resolve native vault once; verify the selected model and domain-specific preflight", "stage exact immutable image and verify OCI source; pin previous image and model", "recreate selected application only; verify native readiness and sibling parity; write durable active receipt", "if failed restore exact prior local pin under same resolved config; retain recovery guard"}
		if !p.ApplySupported {
			p.Steps = append(p.Steps, "exact prior/candidate OCI revisions and reviewed image-only rollback compatibility required before apply")
		}
	}
	if !p.ApplySupported && !isCompatibleApplication(t) {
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

// ReadPlan consumes a previously emitted plan, not executable instructions.
// Recompute all derived fields from the compiled target registry before use.
func ReadPlan(path string, rollback bool) (ReleasePlan, error) {
	var raw ReleasePlan
	st, err := os.Lstat(path)
	if err != nil || !st.Mode().IsRegular() || st.Size() > 64<<10 {
		return raw, errors.New("invalid release plan file")
	}
	f, err := os.Open(path)
	if err != nil {
		return raw, errors.New("cannot open release plan")
	}
	defer f.Close()
	opened, err := f.Stat()
	if err != nil || !os.SameFile(st, opened) {
		return raw, errors.New("release plan changed before open")
	}
	dec := json.NewDecoder(io.LimitReader(f, 64<<10))
	dec.DisallowUnknownFields()
	if dec.Decode(&raw) != nil || dec.Decode(new(any)) != io.EOF {
		return ReleasePlan{}, errors.New("invalid release plan JSON")
	}
	after, statErr := f.Stat()
	if statErr != nil || after.Size() != st.Size() || !after.ModTime().Equal(st.ModTime()) {
		return ReleasePlan{}, errors.New("release plan changed during read")
	}
	target, err := FindTarget(raw.Target.Host, raw.Target.Service)
	if err != nil || target != raw.Target {
		return ReleasePlan{}, errors.New("release plan target no longer matches registry")
	}
	if rollback {
		if raw.Image != "" || raw.BudgetBytes != 0 || raw.RollbackRef == "" || raw.ImageSource != "" || raw.PriorImageSource != "" || raw.RollbackCompatible {
			return ReleasePlan{}, errors.New("not a rollback plan")
		}
		return PlanRollback(target, raw.RollbackRef, raw.ExpectedCurrent, raw.ExpectedSource)
	}
	if raw.RollbackRef != "" || raw.Image == "" {
		return ReleasePlan{}, errors.New("not an image release plan")
	}
	p, err := Plan(target, raw.Image, raw.ExpectedCurrent, raw.BudgetBytes, raw.ExpectedSource, raw.ImageSource)
	if err != nil {
		return ReleasePlan{}, err
	}
	return ConfigureApplicationCompatibility(p, raw.PriorImageSource, raw.RollbackCompatible)
}

// A native application image rollback is only eligible with reviewed
// schema/data compatibility tied to both exact application sources.
// Incompatible migration workflows remain outside this image-only driver.
func ConfigureApplicationCompatibility(p ReleasePlan, prior string, compatible bool) (ReleasePlan, error) {
	if !isCompatibleApplication(p.Target) {
		if prior != "" || compatible {
			return ReleasePlan{}, errors.New("application compatibility options require a qualified application target")
		}
		return p, nil
	}
	if prior != "" && !validRevision(prior) {
		return ReleasePlan{}, errors.New("expected prior app image-source must be exact revision")
	}
	p.PriorImageSource = prior
	p.RollbackCompatible = compatible
	p.ApplySupported = validRevision(p.ImageSource) && validRevision(prior) && compatible
	if p.ApplySupported {
		if len(p.Steps) > 5 {
			p.Steps = p.Steps[:5]
		}
		p.RequiredGates = append(p.RequiredGates, "reviewed backward-compatible data/schema contract for exact prior and candidate OCI revisions")
	}
	return p, nil
}
