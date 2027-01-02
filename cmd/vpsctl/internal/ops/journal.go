package ops

import (
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"
	"syscall"
)

type PinReceipt struct {
	Target      string `json:"target"`
	ConfigID    string `json:"image_config_id"`
	OriginalRef string `json:"original_ref"`
	ConfigHash  string `json:"compose_config_hash"`
	Source      string `json:"source_revision"`
	Ref         string `json:"rollback_ref"`
}
type Recovery struct {
	Target             string     `json:"target"`
	Source             string     `json:"source_revision"`
	Candidate          string     `json:"candidate"`
	Phase              string     `json:"phase"`
	PriorImageSource   string     `json:"prior_image_source_revision,omitempty"`
	ImageSource        string     `json:"image_source_revision,omitempty"`
	RollbackCompatible bool       `json:"reviewed_rollback_compatible,omitempty"`
	Previous           PinReceipt `json:"previous"`
}

func (e Engine) hostState(host string) string { return filepath.Join(e.StateDir, host) }
func (e Engine) recoveryPath(host string) string {
	return filepath.Join(e.hostState(host), "recovery.json")
}
func (e Engine) noRecovery(host string) error {
	if !filepath.IsAbs(e.StateDir) {
		return errors.New("canonical private operation state unavailable")
	}
	if _, err := os.Lstat(e.recoveryPath(host)); !os.IsNotExist(err) {
		return errors.New("unresolved host recovery journal; inspect recovery before mutating")
	}
	return nil
}
func privateDir(path string) error {
	if err := os.MkdirAll(path, 0700); err != nil {
		return errors.New("cannot create private operation state")
	}
	actual, err := filepath.EvalSymlinks(path)
	st, stErr := os.Lstat(path)
	if err != nil || actual != path || stErr != nil || !st.IsDir() || st.Mode().Perm() != 0700 || st.Sys().(*syscall.Stat_t).Uid != uint32(os.Getuid()) {
		return errors.New("operation state must be owner-private real directory")
	}
	return nil
}
func (e Engine) stateReady(host string) error {
	if e.StateDir == "" || !filepath.IsAbs(e.StateDir) {
		return errors.New("invalid operation state path")
	}
	if err := privateDir(e.StateDir); err != nil {
		return err
	}
	return privateDir(e.hostState(host))
}
func syncDirectory(path string) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	return f.Sync()
}
func atomicJSON(path string, value any) error {
	dir := filepath.Dir(path)
	raw, err := json.MarshalIndent(value, "", "  ")
	if err != nil {
		return errors.New("operation state encoding failed")
	}
	f, err := os.CreateTemp(dir, ".vpsctl-")
	if err != nil {
		return errors.New("operation state temp file failed")
	}
	name := f.Name()
	defer os.Remove(name)
	if _, err = f.Write(append(raw, '\n')); err != nil {
		f.Close()
		return errors.New("operation state write failed")
	}
	if err = f.Sync(); err != nil {
		f.Close()
		return errors.New("operation state sync failed")
	}
	if err = f.Close(); err != nil {
		return errors.New("operation state close failed")
	}
	if err = os.Rename(name, path); err != nil {
		return errors.New("operation state rename failed")
	}
	if err = syncDirectory(dir); err != nil {
		return errors.New("operation state directory sync failed")
	}
	return nil
}
func readJSON(path string, dest any) error {
	st, err := os.Lstat(path)
	if err != nil || !st.Mode().IsRegular() || st.Mode().Perm() != 0600 || st.Size() > 16384 || st.Sys().(*syscall.Stat_t).Uid != uint32(os.Getuid()) {
		return errors.New("missing or invalid private operation receipt")
	}
	f, err := os.Open(path)
	if err != nil {
		return errors.New("cannot open operation receipt")
	}
	defer f.Close()
	actual, err := f.Stat()
	if err != nil || !os.SameFile(st, actual) {
		return errors.New("operation receipt changed")
	}
	dec := json.NewDecoder(f)
	dec.DisallowUnknownFields()
	if err = dec.Decode(dest); err != nil {
		return errors.New("invalid operation receipt")
	}
	if err = dec.Decode(new(any)); err != io.EOF {
		return errors.New("trailing operation receipt data")
	}
	return nil
}
func rollbackRef(t Target, id string) string {
	return "vpsctl-rollback/" + t.Host + "-" + t.Service + ":" + strings.TrimPrefix(id, "sha256:")
}
func rollbackID(t Target, ref string) (string, error) {
	prefix := "vpsctl-rollback/" + t.Host + "-" + t.Service + ":"
	if !strings.HasPrefix(ref, prefix) {
		return "", errors.New("rollback ref does not belong to selected target")
	}
	id := "sha256:" + strings.TrimPrefix(ref, prefix)
	if !IsDigest(id) {
		return "", errors.New("rollback ref must retain the full prior config ID")
	}
	return id, nil
}
func (e Engine) pinPath(t Target, id string) string {
	return filepath.Join(e.hostState(t.Host), "pin-"+t.Service+"-"+strings.TrimPrefix(id, "sha256:")+".json")
}
func (e Engine) loadPin(t Target, ref string) (PinReceipt, error) {
	var pin PinReceipt
	id, err := rollbackID(t, ref)
	if err != nil {
		return pin, err
	}
	if err = readJSON(e.pinPath(t, id), &pin); err != nil {
		return pin, err
	}
	if pin.Target != t.Key() || pin.ConfigID != id || pin.Ref != ref || !validConfigHash(pin.ConfigHash) || !validOriginalRef(t, pin.OriginalRef) || !validRevision(pin.Source) {
		return PinReceipt{}, errors.New("rollback receipt identity mismatch")
	}
	return pin, nil
}
func (e Engine) recovery(t Target) (Recovery, error) {
	var r Recovery
	if err := readJSON(e.recoveryPath(t.Host), &r); err != nil {
		return r, err
	}
	if r.Target != t.Key() || r.Previous.Target != t.Key() || r.Previous.Ref != rollbackRef(t, r.Previous.ConfigID) || !IsDigest(r.Previous.ConfigID) {
		return Recovery{}, errors.New("recovery receipt target mismatch")
	}
	return r, nil
}
func (e Engine) clearRecovery(host string) error {
	if err := os.Remove(e.recoveryPath(host)); err != nil {
		return errors.New("cannot remove completed recovery guard")
	}
	return syncDirectory(e.hostState(host))
}
