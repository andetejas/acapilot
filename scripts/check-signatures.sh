#!/bin/sh
# Fails when commits in a range carry an AI-assistant, bot or personal-looking signature: co-author trailers,
# "generated with" lines, session links, or an author/committer email that is not a GitHub noreply address.
# Used by .githooks/commit-msg (one message) and by the CI "hygiene" job (a range of commits).
#   scripts/check-signatures.sh range <base>..<head>
#   scripts/check-signatures.sh message <file>
# The patterns are written with bracketed letters so this file does not match its own search.
set -eu
PATTERN='co-author[e]d-by|generate[d] (with|by)|signed-off-by: .*bo[t]|cl[a]ude|anthro[p]ic|co[p]ilot|chat[g]pt|open[a]i|g[e]mini|sessio[n]_[0-9a-z]{6}|\.ai/(code|chat)/'
OK_EMAIL='@users\.noreply\.github\.com$|^noreply@github\.com$'
fail=0

check_message() {   # $1 = label, stdin = message
    hits=$(grep -i -E -n "$PATTERN" || true)
    if [ -n "$hits" ]; then
        echo "error: $1 contains a signature that must not be in this repository:" >&2
        echo "$hits" | sed 's/^/    /' >&2
        fail=1
    fi
}

case "${1:-}" in
    message)
        check_message "the commit message" < "$2"
        ;;
    range)
        for sha in $(git rev-list "$2"); do
            git log -1 --format=%B "$sha" | check_message "commit $(echo "$sha" | cut -c1-7)"
            for who in "$(git log -1 --format=%ae "$sha")" "$(git log -1 --format=%ce "$sha")"; do
                if ! echo "$who" | grep -E -q "$OK_EMAIL"; then
                    echo "error: commit $(echo "$sha" | cut -c1-7) uses the email '$who'; use your GitHub noreply address" >&2
                    fail=1
                fi
            done
        done
        ;;
    *)
        echo "usage: $0 range <base>..<head> | message <file>" >&2
        exit 2
        ;;
esac
exit "$fail"
