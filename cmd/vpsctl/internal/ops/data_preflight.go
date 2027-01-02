package ops

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"strings"
)

type dataLayout struct {
	source, destination, address string
	ports                        map[string]string // container port -> published port
	network                      string
	pg                           bool
}

func dataProfile(t Target) (dataLayout, bool) {
	switch t.Key() {
	case "b1/postgre":
		return dataLayout{"/var/lib/postgresql/data", "/var/lib/postgresql/data", "100.122.41.16", map[string]string{"5432": "5432"}, "vps_default", true}, true
	case "dev/postgre":
		return dataLayout{"/var/lib/postgresql/data", "/var/lib/postgresql/data", "100.75.198.70", map[string]string{"5432": "5432"}, "vps_default", true}, true
	case "home/minio":
		return dataLayout{"/var/lib/minio", "/data", "100.69.166.78", map[string]string{"9000": "19000", "9001": "19001"}, "vps_default", false}, true
	case "fs/minio":
		return dataLayout{"/var/lib/minio", "/data", "100.66.87.128", map[string]string{"9000": "19000", "9001": "19001"}, "vps_default", false}, true
	default:
		return dataLayout{}, false
	}
}

func dataModel(raw []byte, t Target, layout dataLayout) error {
	var doc struct {
		Name     string
		Networks map[string]struct{ Name string }
		Services map[string]struct {
			Image, Restart string
			Networks       map[string]json.RawMessage
			Ports          []struct {
				HostIP    string `json:"host_ip"`
				Published string
				Target    int
				Protocol  string
			}
			Volumes []struct {
				Type, Source, Target string
				ReadOnly             bool `json:"read_only"`
			}
		}
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	if dec.Decode(&doc) != nil || dec.Decode(new(any)) != io.EOF || doc.Name != "vps" || doc.Networks["default"].Name != layout.network {
		return errors.New("data-service project layout not verified")
	}
	v, ok := doc.Services[t.Service]
	if !ok || !validOriginalRef(t, v.Image) || v.Restart != "unless-stopped" || len(v.Networks) != 1 || string(v.Networks["default"]) != "null" || len(v.Volumes) != 1 || v.Volumes[0].Type != "bind" || v.Volumes[0].Source != layout.source || v.Volumes[0].Target != layout.destination || v.Volumes[0].ReadOnly || len(v.Ports) != len(layout.ports) {
		return errors.New("data-service canonical mount/listener layout differs")
	}
	seen := map[string]bool{}
	for _, p := range v.Ports {
		target := itoaPort(p.Target)
		if p.HostIP != layout.address || p.Protocol != "tcp" || layout.ports[target] != p.Published || seen[target] {
			return errors.New("data-service canonical port differs")
		}
		seen[target] = true
	}
	return nil
}
func itoaPort(v int) string {
	switch v {
	case 5432:
		return "5432"
	case 9000:
		return "9000"
	case 9001:
		return "9001"
	}
	return ""
}
func dataRuntime(raw []byte, layout dataLayout) error {
	var fields []json.RawMessage
	var network, restart string
	var privileged bool
	var mounts []struct {
		Type, Source, Destination string
		RW                        bool
	}
	var ports map[string][]struct{ HostIP, HostPort string }
	if json.Unmarshal(raw, &fields) != nil || len(fields) != 5 ||
		json.Unmarshal(fields[0], &network) != nil || network != layout.network ||
		json.Unmarshal(fields[1], &restart) != nil || restart != "unless-stopped" ||
		json.Unmarshal(fields[2], &privileged) != nil || privileged ||
		json.Unmarshal(fields[3], &mounts) != nil || len(mounts) != 1 || mounts[0].Type != "bind" || mounts[0].Source != layout.source || mounts[0].Destination != layout.destination || !mounts[0].RW ||
		json.Unmarshal(fields[4], &ports) != nil {
		return errors.New("data-service live mount/network/restart boundary differs")
	}
	// An image may expose unused ports, represented as null; no additional
	// actual host bindings are accepted.
	actual := map[string]string{}
	for key, bindings := range ports {
		if len(bindings) == 0 {
			continue
		}
		port, ok := strings.CutSuffix(key, "/tcp")
		if !ok || len(bindings) != 1 || bindings[0].HostIP != layout.address || layout.ports[port] != bindings[0].HostPort {
			return errors.New("data-service live port binding differs")
		}
		actual[port] = bindings[0].HostPort
	}
	if !reflect.DeepEqual(actual, layout.ports) {
		return errors.New("data-service required live ports missing")
	}
	return nil
}

type DataPreflightEvidence struct {
	Target                string   `json:"target"`
	CanonicalLayout       bool     `json:"canonical_layout"`
	RuntimeLayout         bool     `json:"runtime_layout"`
	DataDirectory         bool     `json:"existing_data_directory"`
	DataFreeBytes         uint64   `json:"data_free_bytes"`
	DataFloorBytes        uint64   `json:"data_floor_bytes"`
	DataReserveSufficient bool     `json:"data_reserve_sufficient"`
	CurrentConfigID       string   `json:"current_image_config_id,omitempty"`
	CurrentDigest         string   `json:"current_registry_digest,omitempty"`
	NativeReadiness       bool     `json:"native_readiness"`
	ServerVersion         string   `json:"postgres_binary_version,omitempty"`
	ApplySupported        bool     `json:"apply_supported"`
	RemainingGates        []string `json:"remaining_gates"`
}

// Checks only metadata, native liveness and storage headroom. Never opens the
// database directory contents, queries a record, or lists object buckets.
func (e Engine) DataPreflight(ctx context.Context, t Target, source string, probe func(context.Context, string) error) (out DataPreflightEvidence, err error) {
	out.Target = t.Key()
	out.RemainingGates = []string{"independently verified scoped encrypted backup and restore", "version/data-format migration compatibility", "quiescence, native integrity and exact recovery contract"}
	canonical, err := FindTarget(t.Host, t.Service)
	if err != nil || canonical != t {
		return out, errors.New("data-service registry mismatch")
	}
	layout, ok := dataProfile(t)
	if !ok {
		return out, errors.New("unqualified data-service preflight profile")
	}
	raw, err := e.readOnlySelectedModel(ctx, t, source)
	if err != nil {
		return
	}
	if err = dataModel(raw, t, layout); err != nil {
		return
	}
	out.CanonicalLayout = true
	resolved, err := filepath.EvalSymlinks(layout.source)
	st, stErr := os.Lstat(layout.source)
	if err != nil || stErr != nil || resolved != layout.source || !st.IsDir() {
		return out, errors.New("existing canonical data directory not verified")
	}
	out.DataDirectory = true
	total, free, err := e.Disk(layout.source)
	if err != nil || total == 0 || free > total {
		return out, errors.New("data filesystem headroom unavailable")
	}
	out.DataFreeBytes = free
	out.DataFloorBytes = (total + 4) / 5
	out.DataReserveSufficient = free >= out.DataFloorBytes && free-out.DataFloorBytes >= reserve
	list, err := e.Status(ctx, t.Host, t.Service)
	if err != nil {
		return
	}
	c := list[0]
	if !healthy(c) || !validConfigHash(c.ID) {
		return out, errors.New("data-service runtime not ready")
	}
	raw, err = e.Runner.Run(ctx, false, "docker", "inspect", "--format", `[{{json .HostConfig.NetworkMode}},{{json .HostConfig.RestartPolicy.Name}},{{json .HostConfig.Privileged}},{{json .Mounts}},{{json .NetworkSettings.Ports}}]`, c.ID)
	if err != nil {
		return
	}
	if err = dataRuntime(raw, layout); err != nil {
		return
	}
	out.RuntimeLayout = true
	meta, err := e.image(ctx, c.Image)
	if err != nil || meta.ID != c.Image {
		return out, errors.New("current data-service image config ID not verified")
	}
	out.CurrentConfigID = c.Image
	var digests []string
	for _, ref := range meta.RepoDigests {
		ref = normalizeDigest(ref)
		if ValidateImage(t, ref) == nil {
			digests = append(digests, ref)
		}
	}
	if len(digests) == 1 {
		out.CurrentDigest = digests[0]
	}
	if layout.pg {
		// B1's checked-in healthcheck already uses the configured identity and
		// actual TCP listener. No new database credential or login is introduced.
		if c.Health != "healthy" {
			return out, errors.New("native PostgreSQL healthcheck unavailable")
		}
		version, err := e.Runner.Run(ctx, false, "docker", "exec", c.ID, "postgres", "--version")
		if err != nil {
			return out, errors.New("native PostgreSQL version unavailable")
		}
		v := strings.TrimSpace(string(version))
		if len(v) > 128 || !regexp.MustCompile(`^postgres \(PostgreSQL\) 17\.[0-9]+( \([^\r\n]+\))?$`).MatchString(v) {
			return out, errors.New("unexpected PostgreSQL binary major")
		}
		out.ServerVersion = v
	} else {
		endpoint := minioHomeReady
		if t.Host == "fs" {
			endpoint = minioFSReady
		}
		if err = probe(ctx, endpoint); err != nil {
			return
		}
	}
	out.NativeReadiness = true
	if !out.DataReserveSufficient {
		return out, errors.New("data filesystem below 20% plus reserve floor")
	}
	return out, nil
}
