package ops

import (
	"bytes"
	"compress/gzip"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"time"

	"filippo.io/age"
)

// Same PostgreSQL 17 image used by the existing authenticated backup test.
// Only Dev can create this disposable database. No production connection,
// host mount, published port, network access, or arbitrary Docker arguments.
const restoreImage = "postgres:17@sha256:2c8b5bd9fc09bfde001dd6a6f7cd19294a20be098d555b64c945a1de8a233a49"
const restoreLimit = 128 << 20

type RestoreEvidence struct {
	CleanupVerified             bool   `json:"fixture_cleanup_verified"`
	Target                      string `json:"target"`
	Isolated                    bool   `json:"isolated"`
	CiphertextVerified          bool   `json:"ciphertext_verified"`
	Authenticated               bool   `json:"archive_authenticated"`
	Restored                    bool   `json:"isolated_restore_verified"`
	Fingerprint                 string `json:"public_schema_data_fingerprint,omitempty"`
	SourceParity                bool   `json:"scoped_fingerprint_parity_verified"`
	ProductionReleaseAuthorized bool   `json:"production_release_authorized"`
}

// Authenticate the entire bounded archive before any SQL executes. All
// plaintext stays in process memory and later in the isolated database tmpfs.
// Error strings intentionally exclude file content, credentials and SQL.
func decodeRestoreArchive(path, expected string, pass []byte) ([]byte, error) {
	if !validConfigHash(expected) || filepath.Ext(path) != ".age" || len(pass) < 1 || len(pass) > 1024 {
		return nil, errors.New("exact .age ciphertext digest and bounded passphrase required")
	}
	st, err := os.Lstat(path)
	if err != nil || !st.Mode().IsRegular() || st.Mode().Perm() != 0600 || st.Sys().(*syscall.Stat_t).Uid != uint32(os.Getuid()) || st.Size() <= 0 || st.Size() > restoreLimit {
		return nil, errors.New("archive must be bounded owner-private regular file")
	}
	f, err := os.Open(path)
	if err != nil {
		return nil, errors.New("cannot open encrypted artifact")
	}
	defer f.Close()
	opened, err := f.Stat()
	if err != nil || !os.SameFile(st, opened) {
		return nil, errors.New("archive changed before verification")
	}
	ciphertext, err := io.ReadAll(io.LimitReader(f, restoreLimit+1))
	after, statErr := f.Stat()
	if err != nil || statErr != nil || len(ciphertext) > restoreLimit || int64(len(ciphertext)) != st.Size() || after.Size() != st.Size() || !after.ModTime().Equal(st.ModTime()) || hex.EncodeToString(sumBytes(ciphertext)) != expected {
		return nil, errors.New("ciphertext integrity not verified")
	}
	identity, err := age.NewScryptIdentity(string(pass))
	if err != nil {
		return nil, errors.New("invalid archive passphrase")
	}
	identity.SetMaxWorkFactor(18)
	reader, err := age.Decrypt(bytes.NewReader(ciphertext), identity)
	if err != nil {
		return nil, errors.New("archive authentication failed")
	}
	// Read through the final age authentication tag before opening gzip.
	compressed, err := io.ReadAll(io.LimitReader(reader, restoreLimit+1))
	if err != nil || len(compressed) > restoreLimit {
		return nil, errors.New("archive authentication or size limit failed")
	}
	defer clear(compressed)
	gz, err := gzip.NewReader(bytes.NewReader(compressed))
	if err != nil {
		return nil, errors.New("archive is not expected gzip SQL")
	}
	sql, err := io.ReadAll(io.LimitReader(gz, restoreLimit+1))
	closeErr := gz.Close()
	if err != nil || closeErr != nil || len(sql) == 0 || len(sql) > restoreLimit {
		clear(sql)
		return nil, errors.New("decompressed SQL size/integrity not verified")
	}
	return sql, nil
}
func sumBytes(b []byte) []byte { v := sha256.Sum256(b); return v[:] }

// Fingerprint only the app's public schema. It includes columns/defaults,
// constraints/indexes, sequences, and ordered complete JSON row contents.
// No row, table name, or per-table hash is returned to the operator. The
// independent source must use this exact algorithm and a quiescent snapshot.
const restoreFingerprintSQL = `
SET timezone = 'UTC';
SET statement_timeout = '60s';
SET lock_timeout = '5s';
SET work_mem = '8MB';
CREATE TEMP TABLE vpsctl_evidence (line text NOT NULL);
INSERT INTO vpsctl_evidence
SELECT jsonb_build_array('column',table_name,column_name,ordinal_position,data_type,udt_schema,udt_name,is_nullable,column_default,is_identity,identity_generation)::text FROM information_schema.columns WHERE table_schema='public';
INSERT INTO vpsctl_evidence
SELECT jsonb_build_array('constraint',c.relname,k.conname,pg_get_constraintdef(k.oid))::text FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public';
INSERT INTO vpsctl_evidence
SELECT jsonb_build_array('index',tablename,indexname,indexdef)::text FROM pg_indexes WHERE schemaname='public';
INSERT INTO vpsctl_evidence
SELECT jsonb_build_array('sequence',sequencename,data_type::text,start_value,min_value,max_value,increment_by,cycle,cache_size,last_value)::text FROM pg_sequences WHERE schemaname='public';
DO $vpsctl$
DECLARE t record;
BEGIN
 FOR t IN SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind IN ('r','p') AND NOT c.relispartition ORDER BY c.relname LOOP
  EXECUTE format('INSERT INTO vpsctl_evidence SELECT jsonb_build_array(''rows'',%L,count(*),encode(sha256(convert_to(coalesce(string_agg(to_jsonb(r)::text, E''\\n'' ORDER BY to_jsonb(r)::text COLLATE "C"),''''),''UTF8'')),''hex''))::text FROM public.%I r', t.relname,t.relname);
 END LOOP;
END
$vpsctl$;
SELECT encode(sha256(convert_to(string_agg(line,E'\n' ORDER BY line COLLATE "C"),'UTF8')),'hex') FROM vpsctl_evidence;
`

func restoreContainerArgs(name string) []string {
	return []string{"run", "--detach", "--name", name, "--label", "vpsctl.fixture=accounting-restore", "--pull", "never", "--network", "none", "--read-only", "--user", "999:999", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--memory", "1g", "--cpus", "1", "--pids-limit", "128", "--log-driver", "none", "--tmpfs", "/var/lib/postgresql/data:rw,nosuid,nodev,noexec,size=768m,uid=999,gid=999,mode=0700", "--tmpfs", "/var/run/postgresql:rw,nosuid,nodev,noexec,size=8m,uid=999,gid=999,mode=0700", "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,size=32m,uid=999,gid=999,mode=0700", "--env", "POSTGRES_USER=accounting", "--env", "POSTGRES_DB=accounting", "--env", "POSTGRES_HOST_AUTH_METHOD=trust", restoreImage}
}
func restoreSQL(ctx context.Context, r ExecRunner, id string, input []byte, quiet bool) (string, error) {
	if !validConfigHash(id) {
		return "", errors.New("invalid owned restore fixture identity")
	}
	cmd := r.command(ctx, "docker", "exec", "-i", id, "psql", "-X", "-qAt", "-w", "-U", "accounting", "-d", "accounting", "-v", "ON_ERROR_STOP=1", "--single-transaction", "--file=-")
	cmd.Stdin = bytes.NewReader(input)
	var b boundedBuffer
	b.limit = 4096
	if quiet {
		cmd.Stdout = io.Discard
	} else {
		cmd.Stdout = &b
	}
	if err := cmd.Run(); err != nil || b.overflow {
		return "", errors.New("isolated PostgreSQL SQL operation failed")
	}
	return strings.TrimSpace(string(b.b)), nil
}
func createRestoreFixture(ctx context.Context, r ExecRunner) (string, func() error, error) {
	var token [16]byte
	if _, err := rand.Read(token[:]); err != nil {
		return "", nil, errors.New("cannot allocate unique restore fixture")
	}
	name := "vpsctl-accounting-restore-" + hex.EncodeToString(token[:])
	raw, err := r.Run(ctx, false, "docker", restoreContainerArgs(name)...)
	id := strings.TrimSpace(string(raw))
	// Cleanup uses the exact randomly allocated name (no shared volume removal).
	// If Docker created a container but returned no ID, the random name is still
	// the only possible fixture. Check label before deleting.
	cleanup := func() error {
		c, cancel := context.WithTimeout(context.Background(), 15*time.Second)
		defer cancel()
		// Look up only the exact random fixture name; never remove an unrelated
		// container, even if the initial create response was interrupted.
		ids, err := r.Run(c, false, "docker", "ps", "-aq", "--no-trunc", "--filter", "name=^/"+name+"$")
		if err != nil {
			return errors.New("isolated fixture cleanup cannot be verified")
		}
		found := strings.TrimSpace(string(ids))
		if found == "" {
			return nil
		}
		if !validConfigHash(found) || (validConfigHash(id) && found != id) {
			return errors.New("isolated fixture cleanup identity mismatch")
		}
		label, err := r.Run(c, false, "docker", "inspect", "--format", `{{index .Config.Labels "vpsctl.fixture"}}`, found)
		if err != nil || strings.TrimSpace(string(label)) != "accounting-restore" {
			return errors.New("isolated fixture cleanup ownership mismatch")
		}
		if _, err = r.Run(c, true, "docker", "rm", "-f", found); err != nil {
			return errors.New("isolated fixture cleanup failed")
		}
		ids, err = r.Run(c, false, "docker", "ps", "-aq", "--no-trunc", "--filter", "name=^/"+name+"$")
		if err != nil || strings.TrimSpace(string(ids)) != "" {
			return errors.New("isolated fixture removal not verified")
		}
		return nil
	}
	if err != nil || !validConfigHash(id) {
		if cleanup() != nil {
			return "", nil, errors.New("fixture start failed; cleanup not verified")
		}
		return "", nil, errors.New("isolated PostgreSQL fixture start failed")
	}
	// Exact ID and fixed boundary before executing any SQL.
	raw, err = r.Run(ctx, false, "docker", "inspect", "--format", `[{{json .HostConfig.NetworkMode}},{{json .HostConfig.ReadonlyRootfs}},{{json .HostConfig.Privileged}},{{json .Mounts}},{{json .HostConfig.PortBindings}},{{json .Config.User}}]`, id)
	if err != nil || validateRestoreBoundary(raw) != nil {
		if cleanup() != nil {
			return "", nil, errors.New("fixture boundary failed; cleanup not verified")
		}
		return "", nil, errors.New("restore fixture isolation not verified")
	}
	deadline := time.Now().Add(45 * time.Second)
	for time.Now().Before(deadline) {
		comm, commErr := r.Run(ctx, false, "docker", "exec", id, "cat", "/proc/1/comm")
		if commErr == nil && strings.TrimSpace(string(comm)) == "postgres" {
			if _, readyErr := r.Run(ctx, true, "docker", "exec", id, "pg_isready", "-U", "accounting", "-d", "accounting"); readyErr == nil {
				return id, cleanup, nil
			}
		}
		if err = waitContext(ctx, time.Second); err != nil {
			break
		}
	}
	if cleanup() != nil {
		return "", nil, errors.New("fixture readiness failed; cleanup not verified")
	}
	return "", nil, errors.New("isolated PostgreSQL fixture did not become ready")
}

func validateRestoreBoundary(raw []byte) error {
	// Docker projection uses JSON. Compare exact scalar boundaries, and reject
	// any mounted host or named volume; tmpfs may or may not appear in Mounts.
	var fields []json.RawMessage
	var network, user string
	var ro, privileged bool
	var mounts []struct{ Type, Destination string }
	var ports map[string]json.RawMessage
	if json.Unmarshal(raw, &fields) != nil || len(fields) != 6 ||
		json.Unmarshal(fields[0], &network) != nil || network != "none" ||
		json.Unmarshal(fields[1], &ro) != nil || !ro ||
		json.Unmarshal(fields[2], &privileged) != nil || privileged ||
		json.Unmarshal(fields[3], &mounts) != nil ||
		json.Unmarshal(fields[4], &ports) != nil || len(ports) != 0 ||
		json.Unmarshal(fields[5], &user) != nil || user != "999:999" {
		return errors.New("fixture isolation boundary invalid")
	}
	for _, m := range mounts {
		if m.Type != "tmpfs" || (m.Destination != "/var/lib/postgresql/data" && m.Destination != "/var/run/postgresql" && m.Destination != "/tmp") {
			return errors.New("fixture contains unqualified mount")
		}
	}
	return nil
}

// Only runs after explicit apply and Dev host attestation. A source parity
// claim requires the independent expected fingerprint, not merely restored SQL.
func (e Engine) AccountingRestoreCheck(ctx context.Context, archive, expected, fingerprint string, pass []byte, apply bool) (out RestoreEvidence, err error) {
	out.Target = "dev/disposable-accounting-restore"
	if !validConfigHash(expected) || (fingerprint != "" && !validConfigHash(fingerprint)) {
		return out, errors.New("exact ciphertext and optional expected fingerprint SHA-256 required")
	}
	if !apply {
		return out, nil
	}
	if err = e.checkHost("dev"); err != nil {
		return
	}
	root, err := e.dockerStorage(ctx, "dev")
	if err != nil {
		return
	}
	if err = e.checkDisk(root, 0); err != nil {
		return
	}
	sql, err := decodeRestoreArchive(archive, expected, pass)
	if err != nil {
		return
	}
	defer clear(sql)
	out.CiphertextVerified = true
	out.Authenticated = true
	r, ok := e.Runner.(ExecRunner)
	if !ok {
		return out, errors.New("native isolated restore runner required")
	}
	return restoreAuthenticatedSQL(ctx, r, sql, fingerprint, out)
}

func restoreAuthenticatedSQL(ctx context.Context, r ExecRunner, sql []byte, fingerprint string, out RestoreEvidence) (result RestoreEvidence, err error) {
	id, cleanup, err := createRestoreFixture(ctx, r)
	if err != nil {
		return out, err
	}
	defer func() {
		if cleanupErr := cleanup(); cleanupErr != nil {
			err = errors.Join(err, cleanupErr)
		} else {
			result.CleanupVerified = true
		}
	}()
	out.Isolated = true
	if _, err = restoreSQL(ctx, r, id, []byte("CREATE ROLE accounting_backup NOLOGIN;"), true); err != nil {
		return out, err
	}
	if _, err = restoreSQL(ctx, r, id, sql, true); err != nil {
		return out, err
	}
	out.Restored = true
	out.Fingerprint, err = restoreSQL(ctx, r, id, []byte(restoreFingerprintSQL), false)
	if err != nil || !validConfigHash(out.Fingerprint) {
		return out, errors.New("restored database fingerprint not verified")
	}
	if fingerprint != "" {
		if fingerprint != out.Fingerprint {
			return out, errors.New("independent source fingerprint mismatch")
		}
		out.SourceParity = true
	}
	return out, nil
}
