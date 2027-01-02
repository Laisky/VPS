package ops

import (
	"context"
	"errors"
	"io"
	"os/exec"
)

// ProjectionRunner is used only for a reviewed, fixed command whose stdout
// contains resolved settings. Consume only the typed projection in memory;
// raw stdout and stderr are never returned to the caller or recorded.
type ProjectionRunner interface {
	Project(ctx context.Context, name string, args []string, project func(io.Reader) error) error
}

func (r ExecRunner) Project(ctx context.Context, name string, args []string, project func(io.Reader) error) error {
	return runProjection(r.command(ctx, name, args...), project)
}

func runProjection(cmd *exec.Cmd, project func(io.Reader) error) error {
	out, err := cmd.StdoutPipe()
	if err != nil {
		return errors.New("cannot initialize private projection")
	}
	if err = cmd.Start(); err != nil {
		return errors.New("cannot start projected command")
	}
	// Fail closed on malformed or oversized output. The process group is
	// always reaped, even when validation exits early.
	limited := &io.LimitedReader{R: out, N: (2 << 20) + 1}
	if project(limited) != nil {
		_ = cmd.Cancel()
		_ = cmd.Wait()
		return errors.New("private command projection rejected")
	}
	if _, err = io.Copy(io.Discard, limited); err != nil || limited.N <= 0 {
		_ = cmd.Cancel()
		_ = cmd.Wait()
		return errors.New("private command projection exceeded limit or failed")
	}
	if err = cmd.Wait(); err != nil {
		return errors.New("projected command failed")
	}
	return nil
}
