#!/bin/bash
# Runs only inside the disposable guest. Never changes network settings.
set -u
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
mark(){ printf '\nDF06:%s\n' "$1"; }
grep -Fqw 'dragonforge.internet=1' /proc/cmdline || { mark network-disabled; exit 2; }
for bin in ip timeout getent curl; do
    command -v "$bin" >/dev/null || { printf 'Missing guest program: %s\n' "$bin"; mark network-tools-missing; exit 2; }
done
mark network-test-started
if [[ ${1:-} == --wait ]]; then
    for ((n=0;n<30;n++)); do
        [[ -n "$(ip -4 route show default)" ]] && break
        sleep 1
    done
fi
printf '%s\n' '=== Guest interfaces ==='
ip -br link
ip -br -4 addr
printf '%s\n' '=== IPv4 default route ==='
routes=$(ip -4 route show default)
printf '%s\n' "$routes"
[[ -n "$routes" ]] || { mark network-no-default-route; exit 1; }
mark network-default-route
if command -v nmcli >/dev/null; then timeout 4 nmcli -t -f DEVICE,TYPE,STATE device status || true; fi
printf '%s\n' '=== DNS lookup: example.com ==='
if timeout 8 getent ahostsv4 example.com; then
    mark network-dns-ok
else
    mark network-dns-failed
    exit 1
fi
printf '%s\n' '=== Direct HTTPS request: example.com ==='
if code=$(curl -q -4 --noproxy '*' --proto '=https' --connect-timeout 5 --max-time 12 -fsS -o /dev/null -w '%{http_code}' https://example.com/); then
    printf 'HTTP status %s\n' "$code"
    if [[ "$code" =~ ^2[0-9][0-9]$ ]]; then mark network-https-ok; exit 0; fi
fi
mark network-https-failed
exit 1
