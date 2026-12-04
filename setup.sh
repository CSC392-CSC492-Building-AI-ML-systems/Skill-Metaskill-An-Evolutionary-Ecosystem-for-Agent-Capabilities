#!/usr/bin/env bash
# Sets up Metaskill for GUIDE.md: Hermes, a model, the plugin, the Cisco scanner and the sandbox
# image. Each step checks first and only does what is missing, so it is safe to run again.
# It changes Hermes' settings only through Hermes' own commands and only after asking (the model,
# step 2); it never sees your API key and never removes anything.
#   ./setup.sh            set everything up
#   ./setup.sh --check    change nothing; stop at the first step that is missing
set -u

REPO=$(cd "$(dirname "$0")" && pwd)
HERMES_HOME=${HERMES_HOME:-$HOME/.hermes}
MIN_HERMES=0.22.5
INSTALLER=https://hermes-agent.nousresearch.com/install.sh
CISCO="CSC392-CSC492-Building-AI-ML-systems/Skill-Metaskill-An-Evolutionary-Ecosystem-for-Agent-Capabilities#plugins/metaskill-cisco"
IMAGE="python:3.12-slim@sha256:e70237b264442328526ff29d6b3c43bd8abcf6cbab78a949322fb69b7d91d6b6"
PREVIOUS_MODEL=.previous-model  # the model setup switched from, for ./demo.sh remove
CHECK_ONLY=0
[ "${1:-}" = "--check" ] && CHECK_ONLY=1

ok()   { printf '  \342\234\223 %s\n' "$1"; }
warn() { printf '  ! %s\n' "$1"; }
fail() { printf '  \342\234\227 %s\n' "$1"; exit 1; }
ask()  { [ "$CHECK_ONLY" = 1 ] && return 1; printf '%s [y/N] ' "$1"; read -r reply || reply=; echo; case "$reply" in y|Y|yes|YES) return 0;; *) return 1;; esac; }
version_ok() {  # is $1 at least $2 (dotted numbers)
    [ "$(printf '%s\n%s\n' "$2" "$1" | sort -t. -k1,1n -k2,2n -k3,3n | head -1)" = "$2" ]
}

[ -f "$REPO/plugin.yaml" ] || fail "Run this from the metaskill folder (plugin.yaml not found)."
echo "Setting up Metaskill from $REPO"

# 1. Hermes
echo "1. Hermes"
command -v git >/dev/null 2>&1 || fail "Git is not installed. Install it, then run ./setup.sh again."
version=$(hermes --version 2>/dev/null | grep -Eo '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
if [ -z "$version" ]; then
    warn "Hermes is not installed."
    if ask "Install Hermes now with its official installer ($INSTALLER)?"; then
        script=$(mktemp)
        curl -fsSL "$INSTALLER" -o "$script" || fail "Could not download the Hermes installer."
        bash "$script" || fail "The Hermes installer did not finish. See its messages above."
        rm -f "$script"
        hash -r
        version=$(hermes --version 2>/dev/null | grep -Eo '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
        [ -n "$version" ] || fail "Hermes was installed but is not on your PATH yet. Open a new terminal, then run ./setup.sh again."
    else
        fail "Install Hermes from https://hermes-agent.nousresearch.com/, then run ./setup.sh again."
    fi
fi
if ! version_ok "$version" "$MIN_HERMES"; then
    # Older versions run Metaskill too; only the settings menu needs MIN_HERMES.
    warn "Hermes $version is older than $MIN_HERMES: Metaskill works, but /metaskill evaluate settings shows a list instead of a menu ('hermes update' updates it)."
fi
ok "Hermes $version"

# 2. A model. Hermes asks for the key itself; this script never sees it.
echo "2. Model"
current() { hermes config get "$1" 2>/dev/null | tail -1; }
model=$(current model.default)
if [ -z "$model" ]; then
    warn "Hermes has no model set up."
    if ask "Choose one now with 'hermes model' (it asks for your API key)?"; then
        hermes model || fail "'hermes model' did not finish. Run it yourself, then ./setup.sh again."
        model=$(current model.default)
    fi
    [ -n "$model" ] || fail "Run 'hermes model' to choose a model, then ./setup.sh again."
fi
case "$model" in
    *gpt-6-luna*) ;;
    *)
        provider=$(current model.provider)
        case "$provider" in
            openai|openai-api)
                warn "The guide recommends gpt-6-luna: it drafted test tasks most reliably, judged Config Cleanliness best, and costs about a tenth of gpt-5.4-mini."
                if ask "Switch Hermes' model from $model to gpt-6-luna now?"; then
                    hermes config set model.default gpt-6-luna >/dev/null \
                        || fail "Could not switch: run 'hermes config set model.default gpt-6-luna'."
                    # For './demo.sh remove', which offers to switch back. The first model is kept
                    # if setup is run again.
                    [ -f "$REPO/$PREVIOUS_MODEL" ] || printf '%s\n' "$model" > "$REPO/$PREVIOUS_MODEL"
                    echo "  To switch back later: hermes config set model.default $model (./demo.sh remove offers to)"
                    model=$(current model.default)
                fi ;;
            *)
                warn "The guide's results were measured on OpenAI's gpt-6-luna and gpt-5.4-mini; with $provider, pick a similar model in 'hermes model'." ;;
        esac ;;
esac
ok "Model: $model (to change it: hermes model)"

# 3. The Metaskill plugin: a link from Hermes' plugin folder to this folder.
echo "3. Metaskill plugin"
link="$HERMES_HOME/plugins/metaskill"
if [ -L "$link" ]; then
    target=$(cd "$link" 2>/dev/null && pwd -P)
    if [ "$target" != "$(cd "$REPO" && pwd -P)" ]; then
        fail "$link already points to another copy ($(readlink "$link")). Remove that link (not the folder it points to) and run ./setup.sh again."
    fi
elif [ -e "$link" ]; then
    fail "$link is a folder, not a link to this copy. Move it away and run ./setup.sh again."
elif [ "$CHECK_ONLY" = 0 ]; then
    mkdir -p "$HERMES_HOME/plugins" && ln -s "$REPO" "$link" || fail "Could not link $link."
else
    fail "Not linked: $link"
fi
# `hermes plugins list` is a table: a row starts with "│ <name> │ <status> │".
enabled() { hermes plugins list 2>/dev/null | grep -qE "^│ $1 +│ enabled "; }
listed()  { hermes plugins list 2>/dev/null | grep -qE "^│ $1 +│"; }
if ! enabled metaskill; then
    [ "$CHECK_ONLY" = 1 ] && fail "The metaskill plugin is not enabled."
    hermes plugins enable metaskill --no-allow-tool-override >/dev/null || fail "Could not enable the plugin: run 'hermes plugins enable metaskill'."
    enabled metaskill || fail "The plugin is still not enabled: run 'hermes plugins enable metaskill'."
fi
ok "Metaskill plugin linked and enabled"

# 4. The Cisco skill scanner, for complete Safety scores.
echo "4. Cisco safety scanner"
if ! enabled metaskill-cisco; then
    [ "$CHECK_ONLY" = 1 ] && fail "The metaskill-cisco plugin is not installed and enabled."
    if listed metaskill-cisco; then
        hermes plugins enable metaskill-cisco || fail "Could not enable metaskill-cisco."
    else
        echo "  Installing it: Hermes asks before it installs the scanner."
        # The add-on at this checkout's commit when GitHub has it, so both plugins are one version;
        # otherwise (an unpushed commit) the default branch's, with a warning.
        commit=$(git -C "$REPO" rev-parse HEAD 2>/dev/null)
        if [ -n "$commit" ] && git -C "$REPO" branch -r --contains "$commit" 2>/dev/null | grep -q .; then
            pin="--ref $commit"
        else
            pin=""
            warn "This checkout's commit is not on GitHub, so the Cisco add-on comes from the default branch and may differ."
        fi
        # shellcheck disable=SC2086  # pin is empty or two words
        if ! hermes plugins install "$CISCO" --enable $pin; then
            # A commit on a fork is on a remote but not in $CISCO's repository: try its default branch.
            [ -n "$pin" ] || fail "Could not install metaskill-cisco. See the messages above."
            warn "The Cisco add-on at this commit could not be installed; trying its default branch."
            hermes plugins install "$CISCO" --enable || fail "Could not install metaskill-cisco. See the messages above."
        fi
    fi
    enabled metaskill-cisco || fail "metaskill-cisco is still not enabled: run 'hermes plugins enable metaskill-cisco'."
fi
ok "Cisco scanner installed"

# 5. The sandbox image, for comparing skills (GUIDE.md part 5). Optional.
echo "5. Sandbox (Docker)"
if ! docker info >/dev/null 2>&1; then
    warn "Docker is not running. Everything but part 5 of the guide works; start Docker and run ./setup.sh again for part 5."
elif docker image inspect "$IMAGE" >/dev/null 2>&1; then
    ok "Sandbox image ready"
elif [ "$CHECK_ONLY" = 1 ]; then
    warn "The sandbox image is not downloaded yet."
else
    docker pull -q "$IMAGE" >/dev/null || fail "Could not download the sandbox image."
    ok "Sandbox image downloaded"
fi

echo "Metaskill is ready. Next: ./demo.sh install, then start Hermes from this folder with 'hermes'."
