package ops

import (
	"context"
	"errors"
)

// Shared read-only provenance and local daemon check. Never resolve vault
// references or send selected service settings to a caller.
func (e Engine) readOnlySelectedModel(ctx context.Context, t Target, source string) ([]byte, error) {
	if err := e.checkHost(t.Host); err != nil {
		return nil, err
	}
	if err := e.proveCanonical(ctx); err != nil {
		return nil, err
	}
	rev, err := e.sourceRevision(ctx)
	if err != nil || !validRevision(source) || rev != source {
		return nil, errors.New("reviewed canonical source revision required")
	}
	if _, err = e.dockerStorage(ctx, t.Host); err != nil {
		return nil, err
	}
	return e.Runner.Run(ctx, false, "docker", "compose", "-p", "vps", "--project-directory", e.Root, "-f", "compose/"+t.Host+".yml", "config", "--no-interpolate", "--no-env-resolution", "--format", "json", t.Service)
}
