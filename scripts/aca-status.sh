#!/usr/bin/env bash
# aca-status: one-screen status of every Azure Container App you can see.
# Needs: az (logged in), jq. Uses Azure Resource Graph + ARM revisions API.
set -euo pipefail

API="2024-03-01"
ENV_FILTER=""
WATCH=0
PARALLEL=8
SUBS=()

usage() {
  cat <<EOF
Usage: $(basename "$0") [-e env] [-s subscription-id] [-w seconds] [-p parallel]
  -e  only environments whose name contains this text (e.g. dev, prd)
  -s  subscription id to search (repeatable). Default: all you can access
  -w  keep refreshing every N seconds (Ctrl+C to quit)
  -p  parallel API calls (default 8)

Status:  UP        running with replicas > 0 and healthy
         IDLE      scaled to zero (normal for scale-to-zero apps)
         DEPLOYING provisioning / revision activating
         REV-FAIL  newest revision never became ready (old one still serving)
         UNHEALTHY active revision reports Unhealthy
         STOPPED   app stopped or no active revision
         FAILED    provisioning or revision failed
         UNKNOWN   could not read revisions (permissions?)
EOF
}

while getopts "e:s:w:p:h" o; do
  case $o in
    e) ENV_FILTER=$OPTARG ;;
    s) SUBS+=("$OPTARG") ;;
    w) WATCH=$OPTARG ;;
    p) PARALLEL=$OPTARG ;;
    h) usage; exit 0 ;;
    *) usage; exit 1 ;;
  esac
done

for bin in az jq; do
  command -v "$bin" >/dev/null || { echo "Missing dependency: $bin" >&2; exit 1; }
done
az account show >/dev/null 2>&1 || { echo "Not logged in. Run: az login" >&2; exit 1; }
az extension show -n resource-graph >/dev/null 2>&1 ||
  az extension add -n resource-graph --only-show-errors >/dev/null

if [[ -t 1 ]]; then
  R=$'\e[31m'; G=$'\e[32m'; Y=$'\e[33m'; B=$'\e[36m'; D=$'\e[2m'; N=$'\e[0m'
else
  R=""; G=""; Y=""; B=""; D=""; N=""
fi

TMP_ROOT=$(mktemp -d)
trap 'rm -rf "$TMP_ROOT"' EXIT

# Fetch revisions for one app; always writes one JSON line tagged with the app id.
# The id is never passed to jq as an argument: Git Bash (MSYS) rewrites args that
# look like /paths when calling native Windows jq.exe, which corrupted the ids.
fetch_revisions() {
  local id=$1 dir=$2 out err raw
  out="$dir/rev_${id//\//_}.json"
  err="$dir/err_${id//\//_}.txt"
  if raw=$(az rest --method get \
      --url "https://management.azure.com${id}/revisions?api-version=${API}" 2>"$err"); then
    printf '{"id":"%s","value":%s}\n' "$id" \
      "$(printf '%s' "$raw" | jq -c '.value // []' | tr -d '\r')" > "$out"
  else
    printf '{"id":"%s","error":true,"msg":%s}\n' "$id" \
      "$(tr -d '\r' < "$err" | grep -v '^[[:space:]]*$' | head -n 3 | jq -Rsc . | tr -d '\r')" > "$out"
  fi
}
export -f fetch_revisions
export API

list_apps() {
  local where=""
  if [[ -n $ENV_FILTER ]]; then
    where="| where env contains '${ENV_FILTER//\'/}'"
  fi
  local q="resources
| where type =~ 'microsoft.app/containerapps'
| extend envId = coalesce(tostring(properties.managedEnvironmentId), tostring(properties.environmentId))
| extend env = tostring(split(envId, '/')[8])
${where}
| project id, name, env, resourceGroup,
    prov = tostring(properties.provisioningState),
    running = tostring(properties.runningStatus),
    latest = tostring(properties.latestRevisionName),
    ready = tostring(properties.latestReadyRevisionName)"
  local args=(graph query -q "$q" --first 1000 -o json)
  if ((${#SUBS[@]})); then args+=(--subscriptions "${SUBS[@]}"); fi
  az "${args[@]}" | jq -c '.data[]' | tr -d '\r'
}

read -r -d '' JQ_STATUS <<'JQ' || true
($revs | map({key: .id, value: .}) | from_entries) as $r
| [ $apps[]
    | . as $a
    | ($r[$a.id] // {error: true}) as $rv
    | [ ($rv.value // [])[] | select(.properties.active == true) ] as $act
    | ([ $act[] | .properties.replicas // 0 ] | add // 0) as $reps
    | [ $act[] | .properties.healthState // "" ] as $hs
    | [ $act[] | .properties.runningState // "" ] as $rs
    | ( if $rv.error then "UNKNOWN"
        elif $a.prov == "Failed" or any($rs[]; test("Failed|Degraded"; "i")) then "FAILED"
        elif $a.running == "Stopped" or ($act | length) == 0 then "STOPPED"
        elif ($a.prov | test("InProgress|Updating|Deploying"; "i"))
             or any($rs[]; test("Activating|Processing|Provisioning"; "i")) then "DEPLOYING"
        elif $a.latest != "" and $a.ready != "" and $a.latest != $a.ready then "REV-FAIL"
        elif any($hs[]; . == "Unhealthy") then "UNHEALTHY"
        elif $reps == 0 then "IDLE"
        else "UP" end ) as $st
    | { st: $st,
        rank: ({"FAILED":0,"UNKNOWN":1,"STOPPED":2,"REV-FAIL":3,"UNHEALTHY":4,"DEPLOYING":5,"IDLE":6,"UP":7}[$st]),
        env: (if $a.env == "" then "-" else $a.env end),
        name: $a.name,
        reps: ($reps | tostring),
        rev: ([ $act[].name ] | join(",") | if . == "" then "-" else . end) }
  ]
| sort_by(.env, .rank, .name)[]
| [.st, .env, .name, .reps, .rev] | @tsv
JQ

color_for() {
  case $1 in
    UP) printf '%s' "$G" ;;
    IDLE) printf '%s' "$B" ;;
    DEPLOYING|REV-FAIL|UNHEALTHY) printf '%s' "$Y" ;;
    *) printf '%s' "$R" ;;
  esac
}

run_once() {
  rm -rf "${TMP_ROOT:?}"/*
  list_apps > "$TMP_ROOT/apps.jsonl"
  if [[ ! -s $TMP_ROOT/apps.jsonl ]]; then
    echo "No container apps found${ENV_FILTER:+ matching environment '$ENV_FILTER'}."
    return
  fi

  jq -r '.id' "$TMP_ROOT/apps.jsonl" | tr -d '\r' |
    xargs -P "$PARALLEL" -I{} bash -c 'fetch_revisions "$1" "$2"' _ {} "$TMP_ROOT"
  cat "$TMP_ROOT"/rev_*.json > "$TMP_ROOT/revs.jsonl"

  local rows
  rows=$(jq -rn --slurpfile apps "$TMP_ROOT/apps.jsonl" \
                --slurpfile revs "$TMP_ROOT/revs.jsonl" "$JQ_STATUS" | tr -d '\r')

  printf '%-10s %-24s %-32s %8s  %s\n' STATUS ENVIRONMENT APP REPLICAS "ACTIVE REVISION"
  local last_env=""
  while IFS=$'\t' read -r st env name reps rev; do
    if [[ -n $last_env && $env != "$last_env" ]]; then echo; fi
    last_env=$env
    printf '%s%-10s%s %-24s %-32s %8s  %s%s%s\n' \
      "$(color_for "$st")" "$st" "$N" "$env" "$name" "$reps" "$D" "$rev" "$N"
  done <<<"$rows"

  echo
  printf '%s' "$D"
  cut -f1 <<<"$rows" | sort | uniq -c | awk '{printf "%s %s   ", $1, $2} END {print ""}'
  printf '%s' "$N"

  local first_err
  first_err=$(jq -r 'select(.error) | .msg // empty' "$TMP_ROOT/revs.jsonl" | tr -d '\r' | head -n 1)
  if [[ -n $first_err ]]; then
    printf '%sFirst error: %s%s\n' "$R" "$first_err" "$N"
  fi
}

if (( WATCH > 0 )); then
  while true; do
    out=$(run_once)
    clear
    printf '%s\n%sUpdated %s, refreshing every %ss (Ctrl+C to quit)%s\n' \
      "$out" "$D" "$(date +%T)" "$WATCH" "$N"
    sleep "$WATCH"
  done
else
  run_once
fi
