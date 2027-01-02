package ops

import (
	"context"
	"errors"
)

func isCompatibleApplication(t Target) bool { return isOneAPI(t) || isGraphQL(t) || isGoRamjet(t) }
func (e Engine) ResolvedApplicationRelease(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	switch {
	case isOneAPI(p.Target):
		return e.OneAPIResolvedRelease(ctx, p)
	case isGraphQL(p.Target):
		return e.GraphQLResolvedRelease(ctx, p)
	case isGoRamjet(p.Target):
		return e.GoRamjetResolvedRelease(ctx, p)
	default:
		return ReleaseResult{}, errors.New("unqualified resolved application")
	}
}
func (e Engine) ResolvedApplicationRollback(ctx context.Context, p ReleasePlan) (ReleaseResult, error) {
	switch {
	case isOneAPI(p.Target):
		return e.OneAPIResolvedRollback(ctx, p)
	case isGraphQL(p.Target):
		return e.GraphQLResolvedRollback(ctx, p)
	case isGoRamjet(p.Target):
		return e.GoRamjetResolvedRollback(ctx, p)
	default:
		return ReleaseResult{}, errors.New("unqualified resolved application")
	}
}
func (e Engine) ResolvedApplicationRecoveryClear(ctx context.Context, t Target, expected, source string) error {
	switch {
	case isOneAPI(t):
		return e.OneAPIResolvedRecoveryClear(ctx, t, expected, source)
	case isGraphQL(t):
		return e.GraphQLResolvedRecoveryClear(ctx, t, expected, source)
	case isGoRamjet(t):
		return e.GoRamjetResolvedRecoveryClear(ctx, t, expected, source)
	default:
		return errors.New("unqualified resolved application")
	}
}
