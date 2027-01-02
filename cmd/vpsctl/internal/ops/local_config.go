package ops

import (
	"context"
	"errors"
	"os"
	"os/user"
	"path/filepath"
	"syscall"
)

type LocalConfig struct {
	Host string `json:"host"`
	Root string `json:"root"`
}

func localConfigDir() (string, error) {
	account, err := user.Current()
	if err != nil || !filepath.IsAbs(account.HomeDir) {
		return "", errors.New("local account home unavailable")
	}
	return filepath.Join(account.HomeDir, ".config", "vpsctl"), nil
}

func loadLocalConfig(dir string) (LocalConfig, bool, error) {
	var cfg LocalConfig
	st, err := os.Lstat(dir)
	if os.IsNotExist(err) {
		return cfg, false, nil
	}
	resolved, resolveErr := filepath.EvalSymlinks(dir)
	if err != nil || resolveErr != nil || resolved != dir || !st.IsDir() || st.Mode().Perm() != 0700 || st.Sys().(*syscall.Stat_t).Uid != uint32(os.Getuid()) {
		return cfg, false, errors.New("local vpsctl configuration directory is not owner-private")
	}
	path := filepath.Join(dir, "host.json")
	if _, err = os.Lstat(path); os.IsNotExist(err) {
		return cfg, false, nil
	}
	if err = readJSON(path, &cfg); err != nil {
		return cfg, false, errors.New("local vpsctl configuration is invalid")
	}
	if !ValidHost(cfg.Host) || !filepath.IsAbs(cfg.Root) || filepath.Clean(cfg.Root) != cfg.Root {
		return cfg, false, errors.New("invalid local host/root configuration")
	}
	return cfg, true, nil
}

func LoadLocalConfig() (LocalConfig, bool, error) {
	dir, err := localConfigDir()
	if err != nil {
		return LocalConfig{}, false, err
	}
	return loadLocalConfig(dir)
}

// The configured root is a convenience, never an authorization. Every
// mutating operation still validates the explicitly reviewed source revision,
// exact target and existing native release safeguards.
func (e Engine) ConfigureLocal(ctx context.Context, host, source string, apply bool) (LocalConfig, error) {
	cfg := LocalConfig{Host: host, Root: e.Root}
	if !ValidHost(host) || !validRevision(source) {
		return cfg, errors.New("exact canonical host and reviewed source revision required")
	}
	if err := e.verifySource(ctx, Target{Host: host}, source); err != nil {
		return cfg, err
	}
	if !apply {
		return cfg, nil
	}
	dir, err := localConfigDir()
	if err != nil {
		return cfg, err
	}
	if err = privateDir(dir); err != nil {
		return cfg, err
	}
	return cfg, atomicJSON(filepath.Join(dir, "host.json"), cfg)
}
