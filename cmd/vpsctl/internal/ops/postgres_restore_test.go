package ops

import (
	"bytes"
	"compress/gzip"
	"context"
	"encoding/hex"
	"filippo.io/age"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func encryptedFixture(t *testing.T, sql []byte) (string, string) {
	t.Helper()
	var b bytes.Buffer
	recipient, err := age.NewScryptRecipient("synthetic-vpsctl-restore-only")
	if err != nil {
		t.Fatal(err)
	}
	recipient.SetWorkFactor(12)
	w, err := age.Encrypt(&b, recipient)
	if err != nil {
		t.Fatal(err)
	}
	z := gzip.NewWriter(w)
	if _, err = z.Write(sql); err != nil {
		t.Fatal(err)
	}
	if err = z.Close(); err != nil {
		t.Fatal(err)
	}
	if err = w.Close(); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(t.TempDir(), "synthetic.gz.age")
	if err = os.WriteFile(path, b.Bytes(), 0600); err != nil {
		t.Fatal(err)
	}
	return path, hex.EncodeToString(sumBytes(b.Bytes()))
}
func TestAuthenticatedRestoreArtifact(t *testing.T) {
	sql := []byte("SELECT 1;")
	path, digest := encryptedFixture(t, sql)
	got, err := decodeRestoreArchive(path, digest, []byte("synthetic-vpsctl-restore-only"))
	if err != nil || !bytes.Equal(got, sql) {
		t.Fatal("archive did not authenticate and decode", err)
	}
	if _, err = decodeRestoreArchive(path, digest, []byte("wrong")); err == nil {
		t.Fatal("wrong password accepted")
	}
	if _, err = decodeRestoreArchive(path, strings.Repeat("a", 64), []byte("synthetic-vpsctl-restore-only")); err == nil {
		t.Fatal("wrong ciphertext digest accepted")
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	raw[len(raw)-1] ^= 1
	if err = os.WriteFile(path, raw, 0600); err != nil {
		t.Fatal(err)
	}
	if _, err = decodeRestoreArchive(path, hex.EncodeToString(sumBytes(raw)), []byte("synthetic-vpsctl-restore-only")); err == nil {
		t.Fatal("corrupted age final tag accepted")
	}
	if err = os.Chmod(path, 0644); err != nil {
		t.Fatal(err)
	}
	if _, err = decodeRestoreArchive(path, hex.EncodeToString(sumBytes(raw)), []byte("synthetic-vpsctl-restore-only")); err == nil {
		t.Fatal("nonprivate archive accepted")
	}
}
func TestRestoreFixtureBoundary(t *testing.T) {
	if err := validateRestoreBoundary([]byte(`["none",true,false,[],{},"999:999"]`)); err != nil {
		t.Fatal(err)
	}
	for _, v := range []string{`["bridge",true,false,[],{},"999:999"]`, `["none",false,false,[],{},"999:999"]`, `["none",true,true,[],{},"999:999"]`, `["none",true,false,[{"Type":"bind","Destination":"/tenant"}],{},"999:999"]`, `["none",true,false,[],{"5432/tcp":[{}]},"999:999"]`} {
		if validateRestoreBoundary([]byte(v)) == nil {
			t.Fatal("unqualified runtime accepted")
		}
	}
}
func TestAccountingRestoreDryRun(t *testing.T) {
	e := NewEngine(t.TempDir())
	p, err := e.AccountingRestoreCheck(context.Background(), "not-read", strings.Repeat("a", 64), "", nil, false)
	if err != nil || p.Restored || p.Isolated || p.ProductionReleaseAuthorized {
		t.Fatal("dry run is not a restoration")
	}
}
func TestNativeAccountingRestore(t *testing.T) {
	if os.Getenv("VPSCTL_RESTORE_TEST") != "1" {
		t.Skip("explicit isolated native PostgreSQL test")
	}
	ctx, cancel := context.WithTimeout(t.Context(), 2*time.Minute)
	defer cancel()
	r := ExecRunner{}
	id, cleanup, err := createRestoreFixture(ctx, r)
	if err != nil {
		t.Fatal(err)
	}
	defer cleanup()
	// Produce a real pg_dump from a synthetic source, authenticate/decode
	// the resulting archive and restore into a separately created fixture.
	if _, err = restoreSQL(ctx, r, id, []byte("CREATE ROLE accounting_backup NOLOGIN; CREATE TABLE backup_probe(id integer PRIMARY KEY, label text NOT NULL); INSERT INTO backup_probe VALUES (1,'one'),(2,'two'); GRANT SELECT ON backup_probe TO accounting_backup;"), true); err != nil {
		t.Fatal(err)
	}
	expected, err := restoreSQL(ctx, r, id, []byte(restoreFingerprintSQL), false)
	if err != nil || !validConfigHash(expected) {
		t.Fatal("source fingerprint failed", err)
	}
	dump, err := r.Run(ctx, false, "docker", "exec", id, "pg_dump", "-U", "accounting", "-d", "accounting")
	if err != nil || len(dump) == 0 {
		t.Fatal("synthetic pg_dump failed", err)
	}
	path, digest := encryptedFixture(t, dump)
	sql, err := decodeRestoreArchive(path, digest, []byte("synthetic-vpsctl-restore-only"))
	if err != nil {
		t.Fatal(err)
	}
	defer clear(sql)
	var report RestoreEvidence
	if os.Getenv("VPSCTL_RESTORE_TEST_DEV") == "1" {
		root, err := filepath.Abs("../../../../")
		if err != nil {
			t.Fatal(err)
		}
		report, err = NewEngine(root).AccountingRestoreCheck(ctx, path, digest, expected, []byte("synthetic-vpsctl-restore-only"), true)
		if err != nil || !report.CiphertextVerified || !report.Authenticated {
			t.Fatal("Dev host bound restore command failed", err)
		}
	} else {
		report, err = restoreAuthenticatedSQL(ctx, r, sql, expected, RestoreEvidence{})
	}
	if err != nil || !report.Isolated || !report.Restored || !report.SourceParity || !report.CleanupVerified || report.ProductionReleaseAuthorized {
		t.Fatal("independent isolated restore failed", err)
	}
	// A source-side row mutation must change its fingerprint; the previous
	// encrypted artifact cannot subsequently qualify that changed source.
	if _, err = restoreSQL(ctx, r, id, []byte("UPDATE backup_probe SET label='changed' WHERE id=1"), true); err != nil {
		t.Fatal(err)
	}
	changed, err := restoreSQL(ctx, r, id, []byte(restoreFingerprintSQL), false)
	if err != nil || changed == expected {
		t.Fatal("row mutation not detected")
	}
	if report, err = restoreAuthenticatedSQL(ctx, r, sql, changed, RestoreEvidence{}); err == nil || report.SourceParity {
		t.Fatal("mismatching source fingerprint accepted")
	}
}
