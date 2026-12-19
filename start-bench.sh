#!/bin/bash
set -euo pipefail
kit=${1:-$(python3 -c 'from configuration import KIT_DIR; print(KIT_DIR)')}
scale=${2:-$(python3 -c 'from harness.simulator_config import BENCH; print(BENCH["simulator_time_scale"])')}
cd "$kit"
docker info >/dev/null 2>&1 || service docker start
docker image inspect simlm-bench:rc7 >/dev/null 2>&1 || docker load -i image/simlm-bench.tar
# Keep the supplied volume and restrict the lab to the local machine.
[[ "$scale" == 1 || "$scale" == 5 ]] || exit 2
sed -e 's/- "\([0-9].*\)"/- "127.0.0.1:\1"/' -e "s/SIMLM_TIME_SCALE: .*/SIMLM_TIME_SCALE: \"$scale\"/" compose.yml |
    docker compose -p rc7-kit -f - up -d --pull never
docker compose -p rc7-kit ps
