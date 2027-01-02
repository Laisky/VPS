package ops

import (
	"context"
	"errors"
	"os"
	"strings"
)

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
