#include "warp.h"

#include <cstdio>

int main() {
    for (int trial = 0; trial < 3; ++trial) {
        evs_warp *warp = nullptr;
        char error[256]{};
        const int status = evs_create(32, 24, 0, &warp, error, sizeof(error));
        if (status != EVS_GL || warp != nullptr || error[0] == '\0') {
            std::fprintf(stderr, "Expected a shader compilation error and released lease, got %d: %s\n",
                         status, error);
            return 1;
        }
    }
}
