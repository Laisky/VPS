package ops

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"strconv"
	"strings"
)

type workerModel struct {
	Command      []string
	PreflightEnv map[string]string
	LogDriver    string
	LogOptions   map[string]string
}

func workerEnvironment(raw json.RawMessage) (map[string]string, error) {
	var env map[string]string
	var object map[string]json.RawMessage
	if json.Unmarshal(raw, &object) == nil && object != nil {
		env = make(map[string]string, len(object))
		for name, encoded := range object {
			var value string
			if json.Unmarshal(encoded, &value) != nil {
				// Compose preserves numeric values in the unresolved mapping;
				// only the checked public concurrency setting permits a number.
				var number int
				if name != "CHROMEDP_SEMA_LIMIT" || json.Unmarshal(encoded, &number) != nil {
					return nil, errors.New("worker environment value must be explicit string")
				}
				value = strconv.Itoa(number)
			}
			env[name] = value
		}
		return env, nil
	}
	var values []string
	if json.Unmarshal(raw, &values) != nil {
		return nil, errors.New("invalid unresolved worker environment")
	}
	env = make(map[string]string, len(values))
	for _, entry := range values {
		key, value, ok := strings.Cut(entry, "=")
		if key == "" || !ok {
			return nil, errors.New("unresolved worker environment entry not explicit")
		}
		if _, exists := env[key]; exists {
			return nil, errors.New("duplicate worker environment entry")
		}
		env[key] = value
	}
	return env, nil
}
func parseWorkerModel(reader io.Reader, t Target, ref string) (workerModel, error) {
	var out workerModel
	var doc struct {
		Name     string `json:"name"`
		Networks map[string]struct {
			Name string `json:"name"`
		} `json:"networks"`
		Services struct {
			Worker map[string]json.RawMessage `json:"go-ramjet"`
		} `json:"services"`
	}
	dec := json.NewDecoder(io.LimitReader(reader, 2<<20))
	if !isGoRamjet(t) || dec.Decode(&doc) != nil || dec.Decode(new(any)) != io.EOF || doc.Name != "vps" || doc.Networks["default"].Name != "vps_default" {
		return out, errors.New("Go Ramjet project not verified")
	}
	s := doc.Services.Worker
	allowed := map[string]bool{"image": true, "command": true, "dns": true, "environment": true, "init": true, "logging": true, "networks": true, "ports": true, "restart": true, "stop_grace_period": true, "sysctls": true, "volumes": true}
	for key := range s {
		if !allowed[key] {
			return out, errors.New("unqualified Go Ramjet Compose setting")
		}
	}
	var image, restart string
	var init bool
	var logging struct {
		Driver  string
		Options map[string]string
	}
	var networks map[string]json.RawMessage
	if json.Unmarshal(s["image"], &image) != nil || image != ref || json.Unmarshal(s["restart"], &restart) != nil || restart != "always" || json.Unmarshal(s["init"], &init) != nil || !init ||
		json.Unmarshal(s["logging"], &logging) != nil || logging.Driver != "json-file" || json.Unmarshal(s["networks"], &networks) != nil || len(networks) != 1 || string(networks["default"]) != "null" {
		return out, errors.New("worker base model differs")
	}
	logSize := "50m"
	if t.Host == "home" {
		logSize = "10m"
	}
	if len(logging.Options) != 1 || logging.Options["max-size"] != logSize {
		return out, errors.New("worker logging contract differs")
	}
	var command []string
	if json.Unmarshal(s["command"], &command) != nil {
		var value string
		if json.Unmarshal(s["command"], &value) != nil || strings.ContainsAny(value, "'\"\\\n\r") {
			return out, errors.New("unqualified worker command form")
		}
		command = strings.Fields(value)
	}
	tasks := "heartbeat,gptchat,arweave,jav,telegram_notes,postgres,cv,pieverse_alert"
	if t.Host == "home" {
		tasks = "heartbeat,ssl-monitor,rss,keyword,gptchat"
	}
	if !reflect.DeepEqual(command, []string{"-t", tasks, "--config=", "--debug"}) {
		return out, errors.New("worker task or config source differs")
	}
	env, err := workerEnvironment(s["environment"])
	if err != nil {
		return out, err
	}
	preflight := map[string]string{}
	keys := []string{"RAMJET__SERVER", "RAMJET__LOGGER", "RAMJET__EMAIL", "RAMJET__OPENAI", "RAMJET__REDIS", "RAMJET__DB", "RAMJET__TASKS", "RAMJET__WEB"}
	for _, key := range keys {
		value := env[key]
		if !strings.HasPrefix(value, "${VPS_RESOLVED_RAMJET_GO_VALUE_"+key+":?") || !strings.HasSuffix(value, "}") {
			return out, errors.New("worker config source not canonical unresolved reference")
		}
		preflight[key] = value
		delete(env, key)
	}
	if value, ok := env["CHROMEDP_SEMA_LIMIT"]; ok {
		n, err := strconv.Atoi(value)
		if err != nil || n < 1 || n > 256 {
			return out, errors.New("invalid worker browser concurrency")
		}
		if t.Host == "home" {
			preflight["CHROMEDP_SEMA_LIMIT"] = value
		}
		delete(env, "CHROMEDP_SEMA_LIMIT")
	}
	if t.Host == "b1" {
		expected := map[string]string{"APP_LOG_OTLP_ENDPOINT": oneAPIHTTP, "APP_TRACE_OTLP_ENABLED": "true", "APP_LOG_OTLP_TOKEN_FILE": graphqlTokenTarget, "APP_LOG_OTLP_ALLOW_PRIVATE_HTTP": "true", "APP_LOG_OTLP_HOST": "b1", "APP_LOG_OTLP_ENV": "production"}
		if !reflect.DeepEqual(env, expected) {
			return out, errors.New("worker telemetry configuration differs")
		}
		var ports []struct {
			HostIP    string `json:"host_ip"`
			Published string
			Target    int
			Protocol  string
			Mode      string
		}
		var volumes []struct {
			Type     string
			Source   string
			Target   string
			ReadOnly bool `json:"read_only"`
			Bind     *struct {
				CreateHostPath *bool `json:"create_host_path"`
			}
		}
		if json.Unmarshal(s["ports"], &ports) != nil || len(ports) != 1 || ports[0].HostIP != "100.122.41.16" || ports[0].Published != "24456" || ports[0].Target != 24456 || ports[0].Protocol != "tcp" || ports[0].Mode != "ingress" ||
			json.Unmarshal(s["volumes"], &volumes) != nil || len(volumes) != 1 || volumes[0].Type != "bind" || volumes[0].Source != graphqlTokenSource || volumes[0].Target != graphqlTokenTarget || !volumes[0].ReadOnly || volumes[0].Bind == nil || volumes[0].Bind.CreateHostPath == nil || *volumes[0].Bind.CreateHostPath {
			return out, errors.New("B1 worker port or token mount differs")
		}
	} else {
		if len(env) != 0 || len(s["volumes"]) != 0 || len(s["ports"]) != 0 {
			return out, errors.New("Home worker configuration or mount/port contract differs")
		}
	}
	return workerModel{Command: command, PreflightEnv: preflight, LogDriver: logging.Driver, LogOptions: logging.Options}, nil
}

func ramjetArgs(root, host, project, baseOverlay, overlay string, tail ...string) []string {
	args := []string{"compose", "-p", project, "--project-directory", root, "-f", "compose/" + host + ".yml", "-f", baseOverlay}
	if overlay != "" {
		args = append(args, "-f", overlay)
	}
	return append(args, tail...)
}
func (e Engine) workerModel(ctx context.Context, t Target, baseOverlay, overlay, ref string) (workerModel, error) {
	var model workerModel
	projector, ok := e.Runner.(ProjectionRunner)
	if !ok {
		return model, errors.New("worker model projection unavailable")
	}
	err := projector.Project(ctx, "docker", ramjetArgs(e.Root, t.Host, "vps", baseOverlay, overlay, "config", "--no-interpolate", "--no-env-resolution", "--format", "json", "go-ramjet"), func(r io.Reader) error {
		var err error
		model, err = parseWorkerModel(r, t, ref)
		return err
	})
	return model, err
}

// Create only a private temporary override. Never serialize resolved
// credentials; values here are the checked canonical reference expressions.
func workerOfflineOverride(model workerModel, ref string) (string, string, func(), error) {
	dir, err := os.MkdirTemp("", "vpsctl-ramjet-check-")
	if err != nil {
		return "", "", nil, errors.New("cannot prepare offline worker check")
	}
	path := filepath.Join(dir, "override.yml")
	clean := func() { _ = os.Remove(path); _ = os.Remove(dir) }
	command, err := json.Marshal(append(append([]string(nil), model.Command...), "--check-config"))
	if err != nil {
		clean()
		return "", "", nil, errors.New("cannot encode typed offline command")
	}
	environment, err := json.Marshal(model.PreflightEnv)
	if err != nil {
		clean()
		return "", "", nil, errors.New("cannot encode unresolved worker environment")
	}
	image, err := json.Marshal(ref)
	if err != nil {
		clean()
		return "", "", nil, errors.New("cannot encode immutable worker image")
	}
	doc := "services:\n  go-ramjet:\n    image: " + string(image) + "\n    command: !override " + string(command) + "\n    environment: !override " + string(environment) +
		"\n    volumes: !override []\n    network_mode: none\n    networks: !reset []\n    ports: !reset []\n    sysctls: !reset {}\n    dns: !reset []\n    extra_hosts: !reset []\n    env_file: !reset []\n    read_only: true\n    cap_drop: [ALL]\n    restart: \"no\"\n    healthcheck: {disable: true}\n    logging: !override {driver: none}\n"
	if err = os.WriteFile(path, []byte(doc), 0600); err != nil {
		clean()
		return "", "", nil, errors.New("cannot write private offline check override")
	}
	project := strings.ToLower(filepath.Base(dir))
	return project, path, clean, nil
}
func (e Engine) checkRamjetOffline(ctx context.Context, t Target, baseOverlay, ref string, model workerModel) error {
	// Image-declared anonymous volumes would otherwise create writable mounts
	// despite a read-only root filesystem and an empty Compose volume list.
	raw, err := e.Runner.Run(ctx, false, "docker", "image", "inspect", "--format", `{{with index .Config "Volumes"}}{{json .}}{{else}}null{{end}}`, ref)
	if err != nil {
		return err
	}
	var volumes map[string]json.RawMessage
	if json.Unmarshal(raw, &volumes) != nil || len(volumes) != 0 {
		return errors.New("worker image declares unqualified writable volumes")
	}
	project, overlay, clean, err := workerOfflineOverride(model, ref)
	if err != nil {
		return err
	}
	defer clean()
	_, err = e.Runner.Run(ctx, true, "docker", ramjetArgs(e.Root, t.Host, project, baseOverlay, overlay, "run", "--rm", "--no-deps", "--pull", "never", "--no-TTY", "go-ramjet")...)
	return err
}
