package ops

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"time"
)

type RuntimeSnapshot struct {
	Host       string               `json:"host"`
	Source     string               `json:"source_revision"`
	DockerRoot string               `json:"docker_root"`
	CapturedAt time.Time            `json:"captured_at"`
	Containers map[string]Container `json:"containers"`
}

func (e Engine) Capture(ctx context.Context, host, source string) (RuntimeSnapshot, error) {
	target := Target{Host: host}
	if err := e.verifySource(ctx, target, source); err != nil {
		return RuntimeSnapshot{}, err
	}
	root, err := e.dockerStorage(ctx, host)
	if err != nil {
		return RuntimeSnapshot{}, err
	}
	states, err := e.Snap(ctx)
	if err != nil {
		return RuntimeSnapshot{}, err
	}
	if err = e.verifySource(ctx, target, source); err != nil {
		return RuntimeSnapshot{}, err
	}
	return RuntimeSnapshot{Host: host, Source: source, DockerRoot: root, CapturedAt: time.Now().UTC(), Containers: states}, nil
}

func ReadSnapshot(path string) (RuntimeSnapshot, error) {
	var s RuntimeSnapshot
	st, err := os.Lstat(path)
	if err != nil || !st.Mode().IsRegular() || st.Size() > 1<<20 {
		return s, errors.New("invalid snapshot file")
	}
	f, err := os.Open(path)
	if err != nil {
		return s, errors.New("cannot open snapshot")
	}
	defer f.Close()
	opened, err := f.Stat()
	if err != nil || !os.SameFile(st, opened) {
		return s, errors.New("snapshot changed before open")
	}
	dec := json.NewDecoder(io.LimitReader(f, 1<<20))
	dec.DisallowUnknownFields()
	if dec.Decode(&s) != nil || dec.Decode(new(any)) != io.EOF {
		return RuntimeSnapshot{}, errors.New("invalid snapshot JSON")
	}
	after, statErr := f.Stat()
	if statErr != nil || after.Size() != st.Size() || !after.ModTime().Equal(st.ModTime()) {
		return RuntimeSnapshot{}, errors.New("snapshot changed during read")
	}
	if err = s.validate(); err != nil {
		return RuntimeSnapshot{}, err
	}
	return s, nil
}

func (s RuntimeSnapshot) validate() error {
	if !ValidHost(s.Host) || !validRevision(s.Source) || !filepath.IsAbs(s.DockerRoot) || s.CapturedAt.IsZero() || len(s.Containers) == 0 || len(s.Containers) > 4096 {
		return errors.New("invalid snapshot metadata")
	}
	idPattern := regexp.MustCompile(`^[0-9a-f]{64}$`)
	for id, c := range s.Containers {
		if !idPattern.MatchString(id) || id != c.ID || !IsDigest(c.Image) {
			return errors.New("invalid snapshot container identity")
		}
	}
	return nil
}

type RuntimeEvidence struct {
	Target                    string   `json:"target"`
	Source                    string   `json:"source_revision"`
	Image                     string   `json:"image"`
	ImageConfigID             string   `json:"image_config_id"`
	ImageSource               string   `json:"image_source_revision,omitempty"`
	RuntimeReference          string   `json:"runtime_image_reference"`
	ImmutableRuntimeReference bool     `json:"immutable_runtime_reference"`
	ContainerHealthy          bool     `json:"container_healthy"`
	SiblingsUnchanged         bool     `json:"siblings_unchanged"`
	Application               string   `json:"application_probe"`
	RuntimeVerified           bool     `json:"runtime_verified"`
	RequiredGates             []string `json:"domain_release_requirements"`
}

// VerifyRuntime is read-only shared mechanical evidence for existing release
// workflows, not a substitute for their backup, migration, tenant or workload
// acceptance. Never claim the full release is accepted merely from this result.
func (e Engine) VerifyRuntime(ctx context.Context, t Target, before RuntimeSnapshot, expectedCurrent, source, ref, imageSource string, probe func(context.Context, string) error) (RuntimeEvidence, error) {
	report := RuntimeEvidence{Target: t.Key(), Source: source, Image: ref}
	canonical, err := FindTarget(t.Host, t.Service)
	if err != nil || canonical != t {
		return report, errors.New("target profile mismatch")
	}
	if err = before.validate(); err != nil || before.Host != t.Host {
		return report, errors.New("baseline snapshot host/identity invalid")
	}
	if !IsDigest(expectedCurrent) || !validRevision(source) {
		return report, errors.New("exact expected prior image and reviewed source required")
	}
	if err = ValidateImage(t, ref); err != nil {
		return report, err
	}
	if imageSource != "" && !validRevision(imageSource) {
		return report, errors.New("image-source must be exact source revision")
	}
	if t.Profile == "application-workflow" || t.Profile == "worker-workflow" || t.Profile == "database-migrating" || t.Profile == "tenant-workflow" {
		if !validRevision(imageSource) {
			return report, errors.New("application image-source revision required")
		}
	}
	old, err := TargetContainer(before.Containers, t)
	if err != nil || old.Image != expectedCurrent {
		return report, errors.New("prior target baseline differs")
	}
	if err = e.verifySource(ctx, t, source); err != nil {
		return report, err
	}
	storage, err := e.dockerStorage(ctx, t.Host)
	if err != nil || storage != before.DockerRoot {
		return report, errors.New("Docker storage differs from baseline")
	}
	meta, err := e.image(ctx, ref)
	if err != nil {
		return report, err
	}
	report.ImageConfigID = meta.ID
	if validRevision(meta.SourceRevision) {
		report.ImageSource = meta.SourceRevision
	}
	if imageSource != "" && meta.SourceRevision != imageSource {
		return report, errors.New("OCI image source revision mismatch")
	}
	_, report.RequiredGates = releaseContract(t)
	var prev Container
	for i := 0; i < 2; i++ {
		states, err := e.Snap(ctx)
		if err != nil {
			return report, err
		}
		c, err := TargetContainer(states, t)
		if err != nil || c.Image != meta.ID {
			return report, errors.New("running target does not match exact image")
		}
		report.RuntimeReference = c.ImageRef
		report.ImmutableRuntimeReference = normalizeDigest(c.ImageRef) == normalizeDigest(ref)
		report.ContainerHealthy = healthy(c)
		report.SiblingsUnchanged = SiblingsUnchanged(before.Containers, states, old.ID, c.ID)
		report.Application = e.runtimeApplicationProbe(ctx, t, c, probe)
		if !report.ContainerHealthy || !report.SiblingsUnchanged || report.Application == "failed" {
			return report, errors.New("target readiness or sibling parity failed")
		}
		if i > 0 && c != prev {
			return report, errors.New("target state changed during verification")
		}
		if i == 0 {
			prev = c
			if err = e.Wait(ctx, 2*time.Second); err != nil {
				return report, err
			}
		}
	}
	if err = e.verifySource(ctx, t, source); err != nil {
		return report, err
	}
	report.RuntimeVerified = true
	return report, nil
}
