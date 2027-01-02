package ops

import (
	"os"
	"path/filepath"
	"testing"
)

func TestLocalConfigPrivateCanonical(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "vpsctl")
	_, found, err := loadLocalConfig(dir)
	if err != nil || found {
		t.Fatal("missing config not optional")
	}
	if err = privateDir(dir); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(dir, "host.json")
	cfg := LocalConfig{Host: "home", Root: "/home/laisky/repo/VPS"}
	if err = atomicJSON(path, cfg); err != nil {
		t.Fatal(err)
	}
	got, found, err := loadLocalConfig(dir)
	if err != nil || !found || got != cfg {
		t.Fatal("valid config refused", err)
	}
	if err = os.Chmod(path, 0644); err != nil {
		t.Fatal(err)
	}
	if _, _, err = loadLocalConfig(dir); err == nil {
		t.Fatal("nonprivate config accepted")
	}
	if err = atomicJSON(path, LocalConfig{Host: "home", Root: "./VPS"}); err != nil {
		t.Fatal(err)
	}
	if _, _, err = loadLocalConfig(dir); err == nil {
		t.Fatal("relative root accepted")
	}
	link := filepath.Join(t.TempDir(), "link")
	if err = os.Symlink(dir, link); err != nil {
		t.Fatal(err)
	}
	if _, _, err = loadLocalConfig(link); err == nil {
		t.Fatal("symlink config directory accepted")
	}
}
