package ops

import "testing"

func TestMeTubeIdleProjection(t *testing.T) {
	good := `{"version":1,"idle":true,"available":true,"background_busy":false,"worker_busy":false,"admission_closed":false}`
	if idle, err := parseMeTubeIdle([]byte(good)); err != nil || !idle {
		t.Fatal("quiet observation refused", err)
	}
	busy := `{"version":1,"idle":false,"available":true,"background_busy":false,"worker_busy":true,"admission_closed":false}`
	if idle, err := parseMeTubeIdle([]byte(busy)); err != nil || idle {
		t.Fatal("busy observation accepted")
	}
	for _, bad := range []string{
		`{"version":1,"idle":true,"available":true,"background_busy":false,"worker_busy":true,"admission_closed":false}`,
		`{"version":1,"idle":true,"available":true,"background_busy":false,"worker_busy":false,"admission_closed":true}`,
		`{"version":1,"idle":true,"available":true,"background_busy":false,"worker_busy":false}`,
		`{"version":1,"idle":false,"available":false,"background_busy":false,"worker_busy":false,"admission_closed":false}`,
		`{"version":1,"idle":true,"available":true,"background_busy":false,"worker_busy":false,"admission_closed":false,"tenant":"private"}`,
		good + "{}",
	} {
		if _, err := parseMeTubeIdle([]byte(bad)); err == nil {
			t.Fatal("invalid aggregate accepted")
		}
	}
}
