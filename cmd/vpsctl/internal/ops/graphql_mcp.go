package ops

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net/http"
	"net/netip"
	"regexp"
	"strings"
	"time"
)

var containerIDPattern = regexp.MustCompile(`^[0-9a-f]{64}$`)

const graphqlProtocolVersion = "2026-07-28"

var graphqlRequiredTools = []string{"web_fetch", "web_search", "file_list", "file_read", "file_write", "memory_before_turn", "memory_after_turn"}

type graphQLRPCReply struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      json.RawMessage `json:"id"`
	Error   json.RawMessage `json:"error"`
	Result  struct {
		ResultType        string   `json:"resultType"`
		SupportedVersions []string `json:"supportedVersions"`
		Meta              struct {
			ServerInfo struct {
				Name string `json:"name"`
			} `json:"io.modelcontextprotocol/serverInfo"`
		} `json:"_meta"`
		Tools []struct {
			Name string `json:"name"`
		} `json:"tools"`
		CacheScope string `json:"cacheScope"`
	} `json:"result"`
}

func verifyGraphQLMCP(ctx context.Context, client *http.Client, ip netip.Addr) error {
	if !ip.Is4() || !netip.MustParsePrefix("172.19.0.0/16").Contains(ip) {
		return errors.New("GraphQL direct container address outside approved network")
	}
	url := "http://" + ip.String() + ":17800/.well-known/mcp"
	for _, method := range []string{"server/discover", "tools/list"} {
		payload := map[string]any{"jsonrpc": "2.0", "id": 1, "method": method, "params": map[string]any{"_meta": map[string]any{
			"io.modelcontextprotocol/protocolVersion":    graphqlProtocolVersion,
			"io.modelcontextprotocol/clientInfo":         map[string]string{"name": "release-check", "version": "1"},
			"io.modelcontextprotocol/clientCapabilities": map[string]any{},
		}}}
		raw, err := json.Marshal(payload)
		if err != nil {
			return errors.New("cannot encode fixed MCP probe")
		}
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, url, bytes.NewReader(raw))
		if err != nil {
			return errors.New("cannot initialize fixed MCP probe")
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Accept", "application/json, text/event-stream")
		req.Header.Set("Mcp-Protocol-Version", graphqlProtocolVersion)
		req.Header.Set("Mcp-Method", method)
		response, err := client.Do(req)
		if err != nil {
			return errors.New("GraphQL MCP readiness unavailable")
		}
		contentType, _, mediaErr := mime.ParseMediaType(response.Header.Get("Content-Type"))
		if response.StatusCode != 200 || mediaErr != nil || contentType != "application/json" || len(response.Header.Values("Mcp-Session-Id")) != 0 {
			_ = response.Body.Close()
			return errors.New("GraphQL MCP transport contract failed")
		}
		raw, err = io.ReadAll(io.LimitReader(response.Body, (1<<20)+1))
		_ = response.Body.Close()
		if err != nil || len(raw) > 1<<20 {
			return errors.New("GraphQL MCP response exceeded bound")
		}
		var reply graphQLRPCReply
		if json.Unmarshal(raw, &reply) != nil || reply.JSONRPC != "2.0" || string(bytes.TrimSpace(reply.ID)) != "1" || len(reply.Error) != 0 || reply.Result.ResultType != "complete" {
			return errors.New("invalid GraphQL MCP readiness result")
		}
		if method == "server/discover" {
			found := false
			for _, v := range reply.Result.SupportedVersions {
				if v == graphqlProtocolVersion {
					found = true
				}
			}
			if !found || strings.TrimSpace(reply.Result.Meta.ServerInfo.Name) == "" {
				return errors.New("GraphQL protocol discovery failed")
			}
		} else {
			names := map[string]bool{}
			for _, tool := range reply.Result.Tools {
				names[tool.Name] = true
			}
			for _, name := range graphqlRequiredTools {
				if !names[name] {
					return errors.New("GraphQL required MCP tools missing")
				}
			}
			if reply.Result.CacheScope != "private" {
				return errors.New("GraphQL MCP tool cache scope not private")
			}
		}
	}
	return nil
}

const graphqlAddressFormat = `{{with index .NetworkSettings.Networks "vps_default"}}{{json (index . "IPAddress")}}{{else}}""{{end}}`

func (e Engine) probeGraphQL(ctx context.Context, c Container) error {
	if !healthy(c) || !containerIDPattern.MatchString(c.ID) {
		return errors.New("GraphQL selected runtime not healthy")
	}
	raw, err := e.Runner.Run(ctx, false, "docker", "inspect", "--format", graphqlAddressFormat, c.ID)
	if err != nil {
		return err
	}
	var ipString string
	if json.Unmarshal(raw, &ipString) != nil {
		return errors.New("GraphQL selected address unavailable")
	}
	ip, err := netip.ParseAddr(ipString)
	if err != nil {
		return errors.New("GraphQL direct address invalid")
	}
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil
	defer transport.CloseIdleConnections()
	client := &http.Client{Transport: transport, Timeout: 5 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	return verifyGraphQLMCP(ctx, client, ip)
}
