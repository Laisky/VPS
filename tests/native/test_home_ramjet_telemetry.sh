#!/usr/bin/env bash
set -euo pipefail
# Requires exact canonical collector image and python:3.12-slim already cached.
# Only unique disposable private networks, read-only public config, tmpfs state,
# synthetic credentials and empty OTLP protobuf; never contact production.
root="$(cd -- "$(dirname -- "$0")/../.." && pwd -P)"
image="$(python3 -c 'import sys,yaml; print(yaml.safe_load(open(sys.argv[1]))["services"]["observability-gateway"]["image"])' "$root/compose/home.yml")"
[[ "$image" == otel/opentelemetry-collector-contrib@sha256:* ]]
fixture=$(mktemp -d /tmp/home-ramjet-telemetry-native.XXXXXX)
chmod 755 "$fixture"
cp "$root/configs/home/observability/gateway.yaml" "$fixture/base.yaml"
cp "$root/configs/home/observability/ramjet-python-receiver.yml" "$fixture/receiver.yaml"
cp "$root/configs/home/observability/ramjet-python-disabled.yml" "$fixture/disabled.yaml"
suffix=$(basename "$fixture" | tr -cd 'a-zA-Z0-9')
old="synthetic-gateway-old-$suffix"
new="synthetic-ramjet-producer-$suffix"
collector="synthetic-home-collector-$suffix"
cleanup() {
  docker rm -f "$collector" >/dev/null 2>&1 || true
  docker network rm "$new" >/dev/null 2>&1 || true
  docker network rm "$old" >/dev/null 2>&1 || true
  rm -f -- "$fixture/base.yaml" "$fixture/receiver.yaml" "$fixture/disabled.yaml"
  rmdir -- "$fixture"
}
trap cleanup EXIT
for supplemental in disabled receiver; do
  token_args=()
  if [[ "$supplemental" == receiver ]]; then
    token_args=(-e RAMJET_PYTHON_OTLP_TOKEN=synthetic-new-ramjet-token-only)
  fi
  docker run --rm --pull=never --network none --cap-drop ALL \
    --security-opt no-new-privileges --read-only --memory 512m --cpus 1 \
    --tmpfs /var/lib/otelcol:rw,size=64m,mode=1777 --tmpfs /tmp:rw,size=16m,mode=1777 \
    -e HOME_TOKEN=synthetic-old-gateway-token-only "${token_args[@]}" \
    -v "$fixture/base.yaml:/fixture/base.yaml:ro" \
    -v "$fixture/$supplemental.yaml:/fixture/supplemental.yaml:ro" \
    "$image" validate --config=/fixture/base.yaml --config=/fixture/supplemental.yaml
  printf 'native config validation: %s passed\n' "$supplemental"
done
docker network create --internal --label purpose=synthetic-home-ramjet-telemetry "$old" >/dev/null
docker network create --internal --label purpose=synthetic-home-ramjet-telemetry "$new" >/dev/null
start_gateway() {
  local supplemental="$1"
  local token_args=()
  if [[ "$supplemental" == receiver ]]; then
    token_args=(-e RAMJET_PYTHON_OTLP_TOKEN=synthetic-new-ramjet-token-only)
  fi
  docker run -d --pull=never --name "$collector" --label purpose=synthetic-home-ramjet-telemetry \
    --network "$old" --network-alias gateway --user 1000:1000 --cap-drop ALL \
    --security-opt no-new-privileges --read-only --memory 768m --cpus 1 --pids-limit 128 \
    --tmpfs /var/lib/otelcol:rw,size=64m,mode=1777 --tmpfs /tmp:rw,size=16m,mode=1777 \
    -e GOMEMLIMIT=512MiB -e HOME_TOKEN=synthetic-old-gateway-token-only "${token_args[@]}" \
    -v "$fixture/base.yaml:/fixture/base.yaml:ro" \
    -v "$fixture/$supplemental.yaml:/fixture/supplemental.yaml:ro" \
    "$image" --config=/fixture/base.yaml --config=/fixture/supplemental.yaml >/dev/null
  docker network connect --alias observability-ramjet "$new" "$collector"
}
start_gateway disabled
docker run --rm -i --pull=never --network "$new" --cap-drop ALL --security-opt no-new-privileges \
 --memory 128m --cpus 1 python:3.12-slim python - <<'PYFIXTURE'
import socket,time,urllib.error,urllib.request
host="observability-ramjet"
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
for attempt in range(30):
    try:
        req=urllib.request.Request("http://"+host+":4319/v1/logs",data=b"",headers={"Content-Type":"application/x-protobuf","Authorization":"Bearer synthetic-old-gateway-token-only"},method="POST")
        assert opener.open(req,timeout=2).status==200
        break
    except OSError:
        time.sleep(.5)
else:
    raise AssertionError("old receiver not ready")
for signal in ("logs","metrics","traces"):
    req=urllib.request.Request("http://"+host+":4319/v1/"+signal,data=b"",headers={"Content-Type":"application/x-protobuf","Authorization":"Bearer synthetic-old-gateway-token-only"},method="POST")
    assert opener.open(req,timeout=2).status==200
try:
    socket.create_connection((host,4320),timeout=2).close()
except OSError:
    pass
else:
    raise AssertionError("disabled model unexpectedly listens on producer port")
print("disabled: existing three signals accepted, dedicated port closed")
PYFIXTURE
test "$(docker port "$collector")" = ""
docker rm -f "$collector" >/dev/null
start_gateway receiver
# Confirm neither synthetic receiver publishes a host port.
test "$(docker port "$collector")" = ""
docker run --rm -i --pull=never --network "$new" --cap-drop ALL --security-opt no-new-privileges  --memory 128m --cpus 1 python:3.12-slim python - <<'PY'
import ipaddress
import socket
import time
import urllib.error
import urllib.request
host="observability-ramjet"
old="synthetic-old-gateway-token-only"
new="synthetic-new-ramjet-token-only"
addresses={x[4][0] for x in socket.getaddrinfo(host,4320,socket.AF_UNSPEC,socket.SOCK_STREAM)}
assert len(addresses)==1
assert any(ipaddress.ip_address(next(iter(addresses))) in n for n in map(ipaddress.ip_network, ["10.0.0.0/8","172.16.0.0/12","192.168.0.0/16"]))
try:
    socket.getaddrinfo("gateway", 4319)
except socket.gaierror:
    pass
else:
    raise AssertionError("existing observability network alias leaked")
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def status(port, signal, token=None):
    headers={"Content-Type":"application/x-protobuf"}
    if token is not None:
        headers["Authorization"]="Bearer "+token
    request=urllib.request.Request("http://"+host+":"+str(port)+"/v1/"+signal, data=b"", headers=headers, method="POST")
    try:
        return opener.open(request,timeout=2).status
    except urllib.error.HTTPError as err:
        return err.code
for attempt in range(30):
    try:
        if status(4320,"logs",new)==200:
            break
    except OSError:
        time.sleep(.5)
else:
    raise AssertionError("candidate receiver not ready")
for signal in ("logs","metrics","traces"):
    assert status(4320,signal,new)==200
    assert status(4320,signal,old) in (401,403)
    assert status(4320,signal) in (401,403)
    assert status(4319,signal,new) in (401,403)
    print(signal+": dedicated accepted; existing, absent and cross-receiver bearer denied")
print("producer DNS single RFC1918, old-network alias isolated, no host publish")
PY
docker run --rm -i --pull=never --network "$old" --cap-drop ALL --security-opt no-new-privileges  --memory 128m --cpus 1 python:3.12-slim python - <<'PY'
import socket, urllib.error, urllib.request
try:
    socket.getaddrinfo("observability-ramjet",4320)
except socket.gaierror:
    pass
else:
    raise AssertionError("producer-only alias leaked")
for signal in ("logs","metrics","traces"):
    req=urllib.request.Request("http://gateway:4319/v1/"+signal,data=b"",headers={"Content-Type":"application/x-protobuf","Authorization":"Bearer synthetic-old-gateway-token-only"},method="POST")
    assert urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=2).status==200
    print(signal+": existing authenticated receiver unchanged")
PY
