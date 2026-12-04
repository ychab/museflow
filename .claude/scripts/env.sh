# Sourced by the scripts of the skills: the environment of `make`, in a shell that has no direnv.
set -a
# shellcheck source=/dev/null
source .envrc
set +a

# The database container may publish another port than .envrc says, when its stack was started with DATABASE_PORT
# set: follow it, or `make up-*` would recreate the container on the other port
if port=$(docker port museflow-db 5432/tcp 2>/dev/null | head -1) && [[ -n $port ]]; then
    export DATABASE_PORT=${port##*:}
fi
