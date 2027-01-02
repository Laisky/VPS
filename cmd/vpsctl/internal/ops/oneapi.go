package ops

import (
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/netip"
	"os"
	"regexp"
	"strings"
	"time"
)

const (
	oneAPIHTTP     = "http://observability-edge:4319"
	oneAPIHTTPS    = "https://b1.snake-carp.ts.net:14319"
	oneAPICA       = "/opt/configs/observability/secrets/ca.crt"
	oneAPICATarget = "/run/observability/ca.crt"
)

var edgeBearer = regexp.MustCompile(`^[A-Za-z0-9._~-]+$`)

// Only the exact prefix fields used by the current guarded OneAPI workflow
// are retained. Unrelated credentials in the rendered model are not decoded
// into the proof or returned to the caller.
type otelEnv map[string]string

func (e *otelEnv) UnmarshalJSON(raw []byte) error {
	dec := json.NewDecoder(bytes.NewReader(raw))
	tok, err := dec.Token()
	if err != nil || tok != json.Delim('{') {
		return errors.New("invalid candidate environment")
	}
	out := make(otelEnv)
	for dec.More() {
		tok, err = dec.Token()
		key, ok := tok.(string)
		if err != nil || !ok {
			return errors.New("invalid candidate environment key")
		}
		if strings.HasPrefix(key, "OTEL_EXPORTER_OTLP_") {
			var value string
			if _, exists := out[key]; exists || dec.Decode(&value) != nil {
				return errors.New("invalid OTLP candidate field")
			}
			out[key] = value
		} else {
			// Compose environment values are scalar strings/null. Do not retain them.
			value, err := dec.Token()
			if err != nil {
				return errors.New("invalid candidate environment value")
			}
			if _, ok := value.(string); !ok && value != nil {
				return errors.New("unexpected candidate environment value type")
			}
		}
	}
	if _, err = dec.Token(); err != nil {
		return errors.New("invalid candidate environment close")
	}
	*e = out
	return nil
}

type oneAPIModel struct {
	Name     string `json:"name"`
	Networks map[string]struct {
		Name string `json:"name"`
	} `json:"networks"`
	Services struct {
		OneAPI struct {
			Image       string                     `json:"image"`
			Environment otelEnv                    `json:"environment"`
			ExtraHosts  []string                   `json:"extra_hosts"`
			NetworkMode string                     `json:"network_mode"`
			Networks    map[string]json.RawMessage `json:"networks"`
			Volumes     []struct {
				Type     string `json:"type"`
				Source   string `json:"source"`
				Target   string `json:"target"`
				ReadOnly bool   `json:"read_only"`
			} `json:"volumes"`
		} `json:"oneapi"`
	} `json:"services"`
}

// Keep token unexported, never serialize this value.
type oneAPITransport struct {
	kind  string
	token string
}

func parseOneAPIModel(reader io.Reader, ref, expectedToken string) (oneAPITransport, error) {
	var out oneAPITransport
	if !edgeBearer.MatchString(expectedToken) {
		return out, errors.New("resolved edge authentication unavailable")
	}
	dec := json.NewDecoder(io.LimitReader(reader, 2<<20))
	var m oneAPIModel
	if dec.Decode(&m) != nil || dec.Decode(new(any)) != io.EOF {
		return out, errors.New("invalid selected Compose model")
	}
	service := m.Services.OneAPI
	env := service.Environment
	if m.Name != "vps" || service.Image != ref {
		return out, errors.New("candidate project or image mismatch")
	}
	for k := range env {
		switch k {
		case "OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_INSECURE", "OTEL_EXPORTER_OTLP_CERTIFICATE", "OTEL_EXPORTER_OTLP_HEADERS":
		default:
			return out, errors.New("unqualified OTLP field")
		}
	}
	header := env["OTEL_EXPORTER_OTLP_HEADERS"]
	if header != "Authorization=Bearer%20"+expectedToken {
		return out, errors.New("candidate authentication mismatch")
	}
	networkSet := service.Networks
	if len(networkSet) == 0 {
		networkSet = map[string]json.RawMessage{"default": nil}
	}
	privateNetwork := false
	for name := range networkSet {
		actual := m.Networks[name].Name
		if actual == "" {
			actual = m.Name + "_" + name
		}
		if actual == "vps_default" {
			privateNetwork = true
		}
	}
	certTargetCount := 0
	certMountOK := false
	for _, volume := range service.Volumes {
		if volume.Target == oneAPICATarget {
			certTargetCount++
			if volume.Type == "bind" && volume.Source == oneAPICA && volume.ReadOnly {
				certMountOK = true
			}
		}
	}
	var httpsAliases, httpAliases int
	httpsAliasOK := false
	for _, entry := range service.ExtraHosts {
		if strings.HasPrefix(entry, "b1.snake-carp.ts.net=") {
			httpsAliases++
			httpsAliasOK = entry == "b1.snake-carp.ts.net=100.122.41.16"
		}
		if strings.HasPrefix(entry, "observability-edge=") {
			httpAliases++
		}
	}
	switch env["OTEL_EXPORTER_OTLP_ENDPOINT"] {
	case oneAPIHTTPS:
		if env["OTEL_EXPORTER_OTLP_INSECURE"] != "false" || env["OTEL_EXPORTER_OTLP_CERTIFICATE"] != oneAPICATarget || httpsAliases != 1 || !httpsAliasOK || certTargetCount != 1 || !certMountOK {
			return out, errors.New("HTTPS candidate transport mismatch")
		}
		return oneAPITransport{"https", expectedToken}, nil
	case oneAPIHTTP:
		_, certSet := env["OTEL_EXPORTER_OTLP_CERTIFICATE"]
		if env["OTEL_EXPORTER_OTLP_INSECURE"] != "true" || certSet || httpAliases != 0 || service.NetworkMode != "" || !privateNetwork || certTargetCount != 0 {
			return out, errors.New("private HTTP candidate transport mismatch")
		}
		return oneAPITransport{"http", expectedToken}, nil
	default:
		return out, errors.New("unknown OneAPI telemetry transport")
	}
}

const edgeInspectFormat = `[{{json .Name}},{{json .State.Running}},{{with index .Config "Labels"}}{{json (index . "com.docker.compose.project")}},{{json (index . "com.docker.compose.service")}}{{else}}"",""{{end}},{{with index .NetworkSettings.Networks "vps_default"}}{{json (index . "Aliases")}},{{json (index . "IPAddress")}}{{else}}null,""{{end}}]`

func (e Engine) oneAPIEdgeAddress(ctx context.Context) (netip.Addr, error) {
	var zero netip.Addr
	raw, err := e.Runner.Run(ctx, false, "docker", "ps", "--filter", "network=vps_default", "--quiet", "--no-trunc")
	if err != nil {
		return zero, err
	}
	ids := strings.Fields(string(raw))
	if len(ids) == 0 || len(ids) > 1024 {
		return zero, errors.New("private edge network unavailable")
	}
	idRE := regexp.MustCompile(`^[0-9a-f]{64}$`)
	var candidate netip.Addr
	count := 0
	for _, id := range ids {
		if !idRE.MatchString(id) {
			return zero, errors.New("invalid network container ID")
		}
		raw, err = e.Runner.Run(ctx, false, "docker", "inspect", "--format", edgeInspectFormat, id)
		if err != nil {
			return zero, err
		}
		var fields []json.RawMessage
		if json.Unmarshal(raw, &fields) != nil || len(fields) != 6 {
			return zero, errors.New("network metadata unavailable")
		}
		var running bool
		var name, project, service, ip string
		var aliases []string
		vals := []any{&name, &running, &project, &service, &aliases, &ip}
		for i, v := range vals {
			if json.Unmarshal(fields[i], v) != nil {
				return zero, errors.New("invalid network metadata")
			}
		}
		aliasFound := false
		for _, alias := range aliases {
			if alias == "observability-edge" {
				aliasFound = true
				break
			}
		}
		if !running || !aliasFound {
			continue
		}
		count++
		if name != "/observability-qualification-edge-1" || project != "observability-qualification" || service != "edge" {
			return zero, errors.New("unqualified private alias owner")
		}
		candidate, err = netip.ParseAddr(ip)
		if err != nil || !netip.MustParsePrefix("172.19.0.0/16").Contains(candidate) {
			return zero, errors.New("private edge address outside approved network")
		}
	}
	if count != 1 || !candidate.IsValid() {
		return zero, errors.New("private edge alias is not unique")
	}
	return candidate, nil
}

// An empty authenticated OTLP POST must be admitted to content validation,
// not accepted as metric data. This reproduces the current 401/415 contract.
func verifyOneAPIOTLP(ctx context.Context, client *http.Client, url, token string) error {
	if !edgeBearer.MatchString(token) || (url != oneAPIHTTP+"/v1/metrics" && url != oneAPIHTTPS+"/v1/metrics") {
		return errors.New("invalid fixed telemetry probe")
	}
	for _, authenticated := range []bool{false, true} {
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, url, http.NoBody)
		if err != nil {
			return errors.New("invalid telemetry request")
		}
		req.ContentLength = 0
		if authenticated {
			req.Header.Set("Authorization", "Bearer "+token)
		}
		result, err := client.Do(req)
		if err != nil {
			return errors.New("telemetry probe unavailable")
		}
		code := result.StatusCode
		_ = result.Body.Close()
		expected := http.StatusUnauthorized
		if authenticated {
			expected = http.StatusUnsupportedMediaType
		}
		if code != expected {
			return fmt.Errorf("telemetry admission unexpected status %d", code)
		}
	}
	return nil
}

func (e Engine) probeOneAPITransport(ctx context.Context, proof oneAPITransport) error {
	var tlsConfig *tls.Config
	host, endpoint := "", ""
	switch proof.kind {
	case "http":
		ip, err := e.oneAPIEdgeAddress(ctx)
		if err != nil {
			return err
		}
		host = net.JoinHostPort(ip.String(), "4319")
		endpoint = oneAPIHTTP
	case "https":
		st, err := os.Stat(oneAPICA)
		if err != nil || !st.Mode().IsRegular() || st.Size() > 1<<20 {
			return errors.New("approved telemetry CA unavailable")
		}
		bytes, err := os.ReadFile(oneAPICA)
		if err != nil || len(bytes) > 1<<20 {
			return errors.New("approved telemetry CA unavailable")
		}
		pool := x509.NewCertPool()
		if !pool.AppendCertsFromPEM(bytes) {
			return errors.New("approved telemetry CA invalid")
		}
		tlsConfig = &tls.Config{RootCAs: pool, ServerName: "b1.snake-carp.ts.net", MinVersion: tls.VersionTLS12}
		host = "100.122.41.16:14319"
		endpoint = oneAPIHTTPS
	default:
		return errors.New("unqualified OneAPI telemetry transport")
	}
	client, cleanup := pinnedTelemetryClient(host, tlsConfig)
	defer cleanup()
	return verifyOneAPIOTLP(ctx, client, endpoint+"/v1/metrics", proof.token)
}
func pinnedTelemetryClient(host string, tlsConfig *tls.Config) (*http.Client, func()) {
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil
	transport.TLSClientConfig = tlsConfig
	dialer := net.Dialer{Timeout: 5 * time.Second}
	transport.DialContext = func(ctx context.Context, network, address string) (net.Conn, error) {
		return dialer.DialContext(ctx, network, host)
	}
	client := &http.Client{Transport: transport, Timeout: 5 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	return client, transport.CloseIdleConnections
}
