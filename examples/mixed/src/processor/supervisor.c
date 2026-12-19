/* Example processor scheduled once per rising edge of its own clock.
 * Inputs are typed values; old is this task's previous output.
 * No direct hardware or wall clock access is required. */
#include <stdint.h>
uint64_t jem_evaluate(uint64_t a, uint64_t b, uint64_t time_ps,
                      uint64_t old, uint64_t param) {
    (void)b; (void)time_ps; (void)old;
    return a + param;
}
