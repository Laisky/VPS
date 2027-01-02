package ops

import (
	"context"
	"errors"
	"time"
)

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
	return e.readyWith(ctx, t, expected, expectedHash, func(ctx context.Context, c Container) error { return e.checkProbe(ctx, t, c, probe) })
}
func (e Engine) readyWith(ctx context.Context, t Target, expected, expectedHash string, check func(context.Context, Container) error) (Container, error) {
	var prev Container
	count := 0
	for i := 0; i < 30; i++ {
		states, err := e.Snap(ctx)
		if err == nil {
			c, err := TargetContainer(states, t)
			if err == nil && c.Image == expected && c.ConfigHash == expectedHash && check(ctx, c) == nil {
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
