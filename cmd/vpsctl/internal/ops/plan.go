package ops

import (
	"errors"
	"regexp"
	"strings"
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
