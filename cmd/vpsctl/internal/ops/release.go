package ops

import (
	"context"
	"errors"
	"time"
)

type ReleaseResult struct {
	Image           string `json:"image_config_id"`
	Previous        string `json:"previous_config_id"`
	RollbackRef     string `json:"rollback_ref"`
	Accepted        bool   `json:"accepted"`
	RolledBack      bool   `json:"rolled_back"`
	RecoveryPending bool   `json:"recovery_pending"`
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
