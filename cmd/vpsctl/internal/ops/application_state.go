package ops

import (
	"context"
	"errors"
	"os"
	"path/filepath"
)

type applicationActive struct {
	Target             string `json:"target"`
	ConfigID           string `json:"image_config_id"`
	RuntimeRef         string `json:"runtime_image_ref"`
	ConfigHash         string `json:"compose_config_hash"`
	VPSSource          string `json:"vps_source_revision"`
	ImageSource        string `json:"image_source_revision,omitempty"`
	PriorImageSource   string `json:"prior_image_source_revision,omitempty"`
	RollbackRef        string `json:"rollback_ref,omitempty"`
	RollbackCompatible bool   `json:"reviewed_rollback_compatible,omitempty"`
}

func (e Engine) applicationActivePath(t Target) string {
	return filepath.Join(e.hostState(t.Host), "active-"+t.Service+".json")
}
func (e Engine) checkApplicationActive(t Target, c Container) error {
	path := e.applicationActivePath(t)
	if _, err := os.Lstat(path); os.IsNotExist(err) {
		return nil
	}
	var prev applicationActive
	if err := readJSON(path, &prev); err != nil {
		return errors.New("invalid application active receipt")
	}
	if prev.Target != t.Key() || prev.ConfigID != c.Image || prev.RuntimeRef != c.ImageRef || prev.ConfigHash != c.ConfigHash || !validRevision(prev.VPSSource) {
		return errors.New("current application runtime differs from its durable active receipt")
	}
	return nil
}
func (e Engine) recordApplicationActive(ctx context.Context, p ReleasePlan, c Container) error {
	t, source := p.Target, p.ExpectedSource
	if !healthy(c) || !IsDigest(c.Image) || !validOriginalRef(t, c.ImageRef) || !validConfigHash(c.ConfigHash) || !validRevision(source) {
		return errors.New("cannot record unverified application runtime")
	}
	meta, err := e.image(ctx, c.Image)
	if err != nil || meta.ID != c.Image {
		return errors.New("current application image unavailable")
	}
	receipt := applicationActive{Target: t.Key(), ConfigID: c.Image, RuntimeRef: c.ImageRef, ConfigHash: c.ConfigHash, VPSSource: source}
	// An idempotent release must not erase an already-verified prior rollback
	// association. A real rollback changes image ref/hash and writes new state.
	if p.RollbackCompatible && c.Image == p.ExpectedCurrent {
		var previous applicationActive
		if readJSON(e.applicationActivePath(t), &previous) == nil && previous.Target == receipt.Target && previous.ConfigID == receipt.ConfigID && previous.RuntimeRef == receipt.RuntimeRef && previous.ConfigHash == receipt.ConfigHash && previous.RollbackCompatible && validRevision(previous.VPSSource) {
			return nil
		}
	}
	if validRevision(meta.SourceRevision) {
		receipt.ImageSource = meta.SourceRevision
	}
	if p.RollbackCompatible && c.Image != p.ExpectedCurrent && meta.SourceRevision == p.ImageSource {
		receipt.PriorImageSource = p.PriorImageSource
		receipt.RollbackRef = rollbackRef(t, p.ExpectedCurrent)
		receipt.RollbackCompatible = true
	}
	if err = e.stateReady(t.Host); err != nil {
		return err
	}
	return atomicJSON(e.applicationActivePath(t), receipt)
}

func (e Engine) applicationRecoveryClearWithDriver(ctx context.Context, t Target, expected, source string, driver imageDriver) error {
	if err := e.verifySource(ctx, t, source); err != nil {
		return err
	}
	unlock, err := e.Lock(t.Host)
	if err != nil {
		return err
	}
	defer unlock()
	r, err := e.recovery(t)
	if err != nil || r.Previous.ConfigID != expected || !r.RollbackCompatible || !validRevision(r.PriorImageSource) || !validRevision(r.ImageSource) || (r.Phase != "rolled_back" && r.Phase != "applying") {
		return errors.New("no matching application recovery guard")
	}
	if err = e.quiescent(ctx); err != nil {
		return err
	}
	states, err := e.Snap(ctx)
	if err != nil {
		return err
	}
	current, err := TargetContainer(states, t)
	if err != nil || current.Image != expected || !validOriginalRef(t, current.ImageRef) {
		return errors.New("recovered application image not verified")
	}
	meta, err := e.image(ctx, current.Image)
	if err != nil || meta.SourceRevision != r.PriorImageSource {
		return errors.New("recovered application OCI source differs")
	}
	if err = driver.check(ctx, current); err != nil {
		return err
	}
	// Both the original model and the actual local rollback overlay must remain
	// equivalent to the recorded revision; never clear based solely on image ID.
	if err = checkPriorModelWith(ctx, t, r.Previous.OriginalRef, r.Previous.ConfigHash, driver.modelHash); err != nil {
		return err
	}
	if err = checkPriorModelWith(ctx, t, current.ImageRef, current.ConfigHash, driver.modelHash); err != nil {
		return err
	}
	overlay, cleanup, err := writeOverlay(t, current.ImageRef)
	if err != nil {
		return err
	}
	defer cleanup()
	if err = driver.validateRollback(ctx, current.ImageRef, overlay); err != nil {
		return err
	}
	if err = driver.recordCurrent(ctx, current); err != nil {
		return err
	}
	return e.clearRecovery(t.Host)
}

func validateApplicationApplyPlan(p ReleasePlan) error {
	if !isCompatibleApplication(p.Target) {
		return errors.New("unqualified application target")
	}
	if _, err := Plan(p.Target, p.Image, p.ExpectedCurrent, p.BudgetBytes, p.ExpectedSource, p.ImageSource); err != nil {
		return err
	}
	if !validRevision(p.ExpectedSource) || !validRevision(p.ImageSource) {
		return errors.New("exact app OCI source and VPS source required")
	}
	if !p.RollbackCompatible || !validRevision(p.PriorImageSource) {
		return errors.New("exact prior OCI source and reviewed image-only rollback compatibility required")
	}
	return nil
}
func (e Engine) applicationRollbackCompatibility(ctx context.Context, t Target, current Container, pin PinReceipt, r *Recovery) error {
	// Existing recovery is the authority for an interrupted compatible release;
	// otherwise only the immediately prior pin from the active receipt may be
	// restored. Arbitrary older images are not presumed schema-compatible.
	if !r.RollbackCompatible {
		var active applicationActive
		if err := readJSON(e.applicationActivePath(t), &active); err != nil {
			return errors.New("reviewed application compatibility receipt unavailable")
		}
		if err := e.checkApplicationActive(t, current); err != nil {
			return err
		}
		if !active.RollbackCompatible || active.RollbackRef != pin.Ref {
			return errors.New("rollback pin not covered by current compatibility receipt")
		}
		r.RollbackCompatible = true
		r.PriorImageSource = active.PriorImageSource
		r.ImageSource = active.ImageSource
	}
	if !validRevision(r.PriorImageSource) || !validRevision(r.ImageSource) {
		return errors.New("rollback compatibility source pair unavailable")
	}
	prior, err := e.image(ctx, pin.Ref)
	if err != nil || prior.ID != pin.ConfigID || prior.SourceRevision != r.PriorImageSource {
		return errors.New("retained prior OCI revision differs from reviewed compatibility pair")
	}
	active, err := e.image(ctx, current.Image)
	if err != nil || active.ID != current.Image || active.SourceRevision != r.ImageSource {
		return errors.New("current OCI revision differs from reviewed compatibility pair")
	}
	return nil
}
