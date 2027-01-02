package ops

import (
	"path/filepath"
	"runtime"
	"testing"
)

func TestImageEvidenceBoundToTargetIdentity(t *testing.T) {
	target, _ := FindTarget("b1", "oneapi")
	other, _ := FindTarget("home", "go-ramjet")
	ev := ImageEvidence{Target: target, QualifiedOn: "dev", Image: target.Repository + "@" + oldImage, ConfigID: newImage, Platform: "linux/" + runtime.GOARCH, SourceRevision: revision, CumulativeBytes: 452198200}
	path := filepath.Join(t.TempDir(), "evidence.json")
	if err := atomicJSON(path, ev); err != nil {
		t.Fatal(err)
	}
	got, err := ReadImageEvidence(path, target, ev.Image, revision)
	if err != nil || got.CumulativeBytes != ev.CumulativeBytes {
		t.Fatal("valid measurement not accepted", err)
	}
	if _, err = ReadImageEvidence(path, other, ev.Image, revision); err == nil {
		t.Fatal("wrong target accepted")
	}
	if _, err = ReadImageEvidence(path, target, target.Repository+"@"+newImage, revision); err == nil {
		t.Fatal("wrong archive digest accepted")
	}
	if _, err = ReadImageEvidence(path, target, ev.Image, oldID[:40]); err == nil {
		t.Fatal("wrong source accepted")
	}
	ev.Platform = "linux/not-local"
	if _, err = ValidateImageEvidence(ev, target, ev.Image, revision); err == nil {
		t.Fatal("wrong platform accepted")
	}
}
