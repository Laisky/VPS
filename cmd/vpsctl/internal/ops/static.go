package ops

// statelessSite is a closed profile, never a caller-provided command, endpoint,
// or container setting. Changing an ingress/port/mount contract requires review.
type statelessSite struct {
	published     string
	containerPort int
	restart       string
	public        string
	envFile       string
	dns           bool
}

func staticProfile(t Target) (statelessSite, bool) {
	if t.Host != "b1" || t.Profile != "stateless-pinned" {
		return statelessSite{}, false
	}
	switch t.Service {
	case "channel_boardcast":
		return statelessSite{"14321", 4321, "unless-stopped", broadcastPublic, "configs/b1/broadcastchannel/runtime.env", false}, true
	case "wiki":
		return statelessSite{"21313", 1313, "always", wikiPublic, "", true}, true
	default:
		return statelessSite{}, false
	}
}
