package ops

import (
	"context"
	"errors"
)

// CapturePlan fills exact prior identities from the selected current runtime,
// not a mutable tag, so CI can save one typed plan and apply/recheck it later.
// It does not pull an image or access resolved credentials.
func (e Engine) CapturePlan(ctx context.Context, t Target, ref, source, imageSource string, budget uint64, compatible bool) (ReleasePlan, error) {
	canonical, err := FindTarget(t.Host, t.Service)
	if err != nil || canonical != t {
		return ReleasePlan{}, errors.New("target profile mismatch")
	}
	if err = ValidateImage(t, ref); err != nil {
		return ReleasePlan{}, err
	}
	if budget == 0 || !validRevision(source) {
		return ReleasePlan{}, errors.New("reviewed source and uncompressed candidate budget required")
	}
	if err = e.verifySource(ctx, t, source); err != nil {
		return ReleasePlan{}, err
	}
	if err = e.noRecovery(t.Host); err != nil {
		return ReleasePlan{}, err
	}
	if _, err = e.dockerStorage(ctx, t.Host); err != nil {
		return ReleasePlan{}, err
	}
	before, err := e.Snap(ctx)
	if err != nil {
		return ReleasePlan{}, err
	}
	old, err := TargetContainer(before, t)
	if err != nil || !healthy(old) {
		return ReleasePlan{}, errors.New("healthy selected prior runtime required")
	}
	var priorSource string
	if isCompatibleApplication(t) {
		if err = e.checkApplicationActive(t, old); err != nil {
			return ReleasePlan{}, err
		}
		meta, err := e.image(ctx, old.Image)
		if err != nil || meta.ID != old.Image || !validRevision(meta.SourceRevision) {
			return ReleasePlan{}, errors.New("exact prior application OCI source identity unavailable")
		}
		priorSource = meta.SourceRevision
	}
	p, err := Plan(t, ref, old.Image, budget, source, imageSource)
	if err != nil {
		return ReleasePlan{}, err
	}
	p, err = ConfigureApplicationCompatibility(p, priorSource, compatible)
	if err != nil {
		return ReleasePlan{}, err
	}
	after, err := e.Snap(ctx)
	if err != nil || !SiblingsUnchanged(before, after, "", "") {
		return ReleasePlan{}, errors.New("runtime drift while capturing plan")
	}
	if err = e.verifySource(ctx, t, source); err != nil {
		return ReleasePlan{}, err
	}
	return p, nil
}
