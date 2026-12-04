#!/bin/sh
# Build the end-to-end BC2/BC3 -> BC1 -> ASTC harness on the host.
set -eu
cd "$(dirname "$0")"
cc -O2 -std=c11 -Wall -Wextra -Wno-unused-function \
    -I../../shims/metal \
    chain.c ../../shims/metal/spbcdecode.c ../../shims/metal/spbcastc.c \
    ../../shims/metal/spbclayout.c -lm -o chain
echo "built ./chain"
