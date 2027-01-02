package ops

import (
	"context"
	"errors"
)

// imageDriver is an internal typed profile. Nothing in this interface can
// be selected as arbitrary caller commands; the compiled registry supplies all
// behavior, and every profile shares exact image and recovery guards.
type imageDriver struct {
	stabilize        func(context.Context, Container) error
	validate         func(context.Context, string, string) error
	modelHash        func(context.Context, string) (string, error)
	activate         func(context.Context, string) error
	check            func(context.Context, Container) error
	orphanCheck      func(context.Context, Container) error
	verifyStage      func(context.Context, string, string) error
	record           func(context.Context, Container) error
	rollbackValidate func(context.Context, string, string) error
	canonical        func(context.Context, Container) (string, error)
	rollbackGuard    func(context.Context, Container, PinReceipt, *Recovery) error
}

func (e Engine) staticDriver(t Target, probe func(context.Context, string) error) imageDriver {
	return imageDriver{
		validate: func(ctx context.Context, ref, overlay string) error {
			canonical, err := e.staticModel(ctx, t)
			if err != nil || overlay != "" || canonical != ref {
				return errors.New("reviewed canonical image pin must equal candidate")
			}
			return nil
		},
		modelHash: func(ctx context.Context, overlay string) (string, error) { return e.modelHash(ctx, t, overlay) },
		activate:  func(ctx context.Context, overlay string) error { return e.activate(ctx, t, overlay) },
		check:     func(ctx context.Context, c Container) error { return e.checkProbe(ctx, t, c, probe) },
		canonical: func(ctx context.Context, c Container) (string, error) { return e.staticModel(ctx, t) },
	}
}
func (d imageDriver) checkExisting(ctx context.Context, c Container) error {
	if d.orphanCheck != nil {
		return d.orphanCheck(ctx, c)
	}
	return nil
}
func (d imageDriver) verifyStaged(ctx context.Context, ref, id string) error {
	if d.verifyStage != nil {
		return d.verifyStage(ctx, ref, id)
	}
	return nil
}
func (d imageDriver) recordCurrent(ctx context.Context, c Container) error {
	if d.record != nil {
		return d.record(ctx, c)
	}
	return nil
}
func (d imageDriver) validateRollback(ctx context.Context, ref, overlay string) error {
	if d.rollbackValidate != nil {
		return d.rollbackValidate(ctx, ref, overlay)
	}
	return nil
}

func (d imageDriver) stabilizeCurrent(ctx context.Context, c Container) error {
	if d.stabilize != nil {
		return d.stabilize(ctx, c)
	}
	return nil
}
