package ops

import (
	"context"
	"encoding/json"
	"errors"
	"runtime"
)

type ImageEvidence struct {
	Target          Target `json:"target"`
	QualifiedOn     string `json:"qualified_on"`
	Image           string `json:"image"`
	ConfigID        string `json:"image_config_id"`
	Platform        string `json:"platform"`
	SourceRevision  string `json:"image_source_revision,omitempty"`
	CumulativeBytes uint64 `json:"measured_cumulative_image_bytes"`
}

// Measure an already-local immutable candidate on the designated host;
// this never pulls, runs or prunes any image. Registry descriptor byte sizes
// are compressed content sizes and are not used as unpacked allocation proof.
func (e Engine) MeasureImage(ctx context.Context, host string, t Target, ref, source string) (out ImageEvidence, err error) {
	canonical, err := FindTarget(t.Host, t.Service)
	if err != nil || canonical != t || ValidateImage(t, ref) != nil {
		return out, errors.New("unqualified target/image measurement")
	}
	if source != "" && !validRevision(source) {
		return out, errors.New("expected exact OCI source revision")
	}
	if err = e.checkHost(host); err != nil {
		return
	}
	if _, err = e.dockerStorage(ctx, host); err != nil {
		return
	}
	meta, err := e.image(ctx, ref)
	if err != nil {
		return
	}
	if source != "" && meta.SourceRevision != source {
		return out, errors.New("measured image source differs")
	}
	raw, err := e.Runner.Run(ctx, false, "docker", "image", "inspect", "--format", `[{{json .Id}},{{json .Size}}]`, ref)
	if err != nil {
		return
	}
	var fields []json.RawMessage
	var id string
	var size uint64
	if json.Unmarshal(raw, &fields) != nil || len(fields) != 2 || json.Unmarshal(fields[0], &id) != nil || id != meta.ID || json.Unmarshal(fields[1], &size) != nil || size == 0 {
		return out, errors.New("local cumulative image size not verified")
	}
	out = ImageEvidence{Target: t, QualifiedOn: host, Image: ref, ConfigID: id, Platform: "linux/" + runtime.GOARCH, CumulativeBytes: size}
	if validRevision(meta.SourceRevision) {
		out.SourceRevision = meta.SourceRevision
	}
	return out, nil
}
func ValidateImageEvidence(v ImageEvidence, t Target, ref, source string) (uint64, error) {
	if ref == "" {
		ref = v.Image
	}
	canonical, err := FindTarget(t.Host, t.Service)
	if err != nil || canonical != t || v.Target != t || !ValidHost(v.QualifiedOn) ||
		ValidateImage(t, v.Image) != nil || ref != v.Image || !IsDigest(v.ConfigID) ||
		v.Platform != "linux/"+runtime.GOARCH || v.CumulativeBytes == 0 ||
		(v.SourceRevision != "" && !validRevision(v.SourceRevision)) ||
		(source != "" && v.SourceRevision != source) {
		return 0, errors.New("image allocation evidence does not match reviewed target/image/platform/source")
	}
	return v.CumulativeBytes, nil
}
func ReadImageEvidence(path string, t Target, ref, source string) (ImageEvidence, error) {
	var v ImageEvidence
	if err := readJSON(path, &v); err != nil {
		return v, errors.New("invalid owner-private image evidence file")
	}
	if _, err := ValidateImageEvidence(v, t, ref, source); err != nil {
		return ImageEvidence{}, err
	}
	return v, nil
}
