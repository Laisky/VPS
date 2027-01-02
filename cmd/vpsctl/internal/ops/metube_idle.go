package ops

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"time"
)

type MeTubeIdleEvidence struct {
	Source               string `json:"image_source_revision,omitempty"`
	Samples              int    `json:"quiet_samples"`
	ObservationAvailable bool   `json:"observation_available"`
	Idle                 bool   `json:"observed_idle"`
	AdmissionClosed      bool   `json:"admission_closed"`
	ApplySupported       bool   `json:"apply_supported"`
}

// The local observer intentionally cannot grant release authority. All five
// booleans must be explicitly present and logically consistent, and even
// a quiet sample always states that admission remains open.
func parseMeTubeIdle(raw []byte) (bool, error) {
	var v struct {
		Version         int
		Idle            *bool
		Available       *bool
		BackgroundBusy  *bool `json:"background_busy"`
		WorkerBusy      *bool `json:"worker_busy"`
		AdmissionClosed *bool `json:"admission_closed"`
	}
	if len(raw) > 4096 {
		return false, errors.New("oversized MeTube aggregate")
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	if dec.Decode(&v) != nil || dec.Decode(new(any)) != io.EOF || v.Version != 1 ||
		v.Idle == nil || v.Available == nil || v.BackgroundBusy == nil || v.WorkerBusy == nil || v.AdmissionClosed == nil || *v.AdmissionClosed ||
		*v.Idle != (*v.Available && !*v.BackgroundBusy && !*v.WorkerBusy) {
		return false, errors.New("MeTube aggregate contract not verified")
	}
	if !*v.Available {
		return false, errors.New("MeTube worker observer not ready")
	}
	return *v.Idle, nil
}

// A read-only observation against a reviewed, exact source-labeled instance.
// Never invoke a public route or inspect tenant files. This does not close
// ingress, stop scheduled background work or claim release authorization.
func (e Engine) MeTubeIdle(ctx context.Context, source, imageSource string, probe func(context.Context, string) error) (out MeTubeIdleEvidence, err error) {
	if !validRevision(imageSource) {
		return out, errors.New("reviewed MeTube observer source revision required")
	}
	pre, err := e.MeTubePreflight(ctx, source, probe)
	if err != nil {
		return out, err
	}
	if pre.CurrentImageSource != imageSource {
		return out, errors.New("running MeTube image lacks exact reviewed observer source revision")
	}
	out.Source = imageSource
	var prior Container
	for i := 0; i < 5; i++ {
		list, err := e.Status(ctx, "home", "metube")
		if err != nil {
			return out, err
		}
		c := list[0]
		ref, err := metubeDigest(c.ImageRef)
		if err != nil || ref != pre.CurrentImage || !healthy(c) || c.Health != "healthy" || !validConfigHash(c.ID) {
			return out, errors.New("MeTube observer runtime identity changed")
		}
		meta, err := e.image(ctx, ref)
		if err != nil || meta.ID != c.Image || meta.SourceRevision != imageSource {
			return out, errors.New("MeTube observer image provenance changed")
		}
		if i == 0 {
			prior = c
		} else if c.ID != prior.ID || c.Image != prior.Image || c.Restarts != prior.Restarts || c.Started != prior.Started {
			return out, errors.New("MeTube container restarted during observation")
		}
		raw, err := e.Runner.Run(ctx, false, "docker", "exec", "--user", "1000:1000", c.ID, "curl", "--fail", "--silent", "--max-time", "3", "--unix-socket", "/tmp/metube-release-observation/idle.sock", "http://localhost/idle")
		if err != nil {
			return out, errors.New("local MeTube idle observer unavailable")
		}
		idle, err := parseMeTubeIdle(raw)
		if err != nil {
			return out, err
		}
		out.ObservationAvailable = true
		if !idle {
			return out, errors.New("MeTube observed in-flight work; release not ready")
		}
		out.Samples++
		if i < 4 {
			if err := waitContext(ctx, 2*time.Second); err != nil {
				return out, err
			}
		}
	}
	out.Idle = true
	return out, nil
}
