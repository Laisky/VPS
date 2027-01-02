package ops

import (
	"context"
	"errors"
)

func (e Engine) restoreWithDriver(ctx context.Context, t Target, pin PinReceipt, r Recovery, driver imageDriver) (Container, error) {
	meta, err := e.image(ctx, pin.Ref)
	if err != nil || meta.ID != pin.ConfigID {
		return Container{}, errors.New("retained prior image unavailable")
	}
	if err = checkPriorModelWith(ctx, t, pin.OriginalRef, pin.ConfigHash, driver.modelHash); err != nil {
		return Container{}, err
	}
	overlay, clean, err := writeOverlay(t, pin.Ref)
	if err != nil {
		return Container{}, err
	}
	defer clean()
	if err = driver.validateRollback(ctx, pin.Ref, overlay); err != nil {
		return Container{}, err
	}
	hash, err := driver.modelHash(ctx, overlay)
	if err != nil {
		return Container{}, err
	}
	if err = driver.activate(ctx, overlay); err != nil {
		return Container{}, err
	}
	current, err := e.readyWith(ctx, t, pin.ConfigID, hash, driver.check)
	if err != nil {
		return Container{}, err
	}
	if err = driver.stabilizeCurrent(ctx, current); err != nil {
		return Container{}, err
	}
	if err = driver.recordCurrent(ctx, current); err != nil {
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
	if isOneAPI(t) {
		return e.RunOneAPIRollback(ctx, p)
	}
	if isGraphQL(t) {
		return e.RunGraphQLRollback(ctx, p)
	}
	if isGoRamjet(t) {
		return e.RunGoRamjetRollback(ctx, p)
	}
	return e.rollbackWithDriver(ctx, p, e.staticDriver(t, probe))
}
func (e Engine) rollbackWithDriver(ctx context.Context, p ReleasePlan, driver imageDriver) (res ReleaseResult, err error) {
	t := p.Target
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
	before, err := e.Snap(ctx)
	if err != nil {
		return res, err
	}
	current, err := TargetContainer(before, t)
	if err != nil || current.Image != p.ExpectedCurrent {
		return res, errors.New("rollback current config ID does not match")
	}
	canonical, err := driver.canonical(ctx, current)
	if err != nil {
		return res, err
	}
	if err = checkPriorModelWith(ctx, t, current.ImageRef, current.ConfigHash, driver.modelHash); err != nil {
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
	if driver.rollbackGuard != nil {
		if err = driver.rollbackGuard(ctx, current, pin, &r); err != nil {
			return res, err
		}
	}
	if err = atomicJSON(e.recoveryPath(t.Host), r); err != nil {
		return res, err
	}
	res = ReleaseResult{Image: pin.ConfigID, Previous: current.Image, RollbackRef: pin.Ref, RecoveryPending: true}
	restored, err := e.restoreWithDriver(ctx, t, pin, r, driver)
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
	if isOneAPI(t) {
		return e.RunOneAPIRecoveryClear(ctx, t, expected, source)
	}
	if isGraphQL(t) {
		return e.RunGraphQLRecoveryClear(ctx, t, expected, source)
	}
	if isGoRamjet(t) {
		return e.RunGoRamjetRecoveryClear(ctx, t, expected, source)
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
