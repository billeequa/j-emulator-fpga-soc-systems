#ifndef JEM_MODEL_API_H
#define JEM_MODEL_API_H
#include <stdint.h>
#include <stddef.h>
/* J-Emulator native task ABI v2. Host C, explicit virtual timing.
 * No real pointer dereferences into a modeled address space.
 */
#define JEM_TASK_ABI 2u
enum { JEM_IDLE=0, JEM_READ=1, JEM_WRITE=2, JEM_WAIT=3, JEM_HALT=4, JEM_IRQ_ACK=5 };
enum { JEM_OK=0, JEM_UNMAPPED=1, JEM_ALIGNMENT=2, JEM_ACCESS=3 };
typedef struct {
    uint32_t abi;
    uint32_t status;       /* completion status from previous request */
    uint32_t data;         /* previous read result, otherwise zero */
    uint32_t first;        /* true only on initial task invocation */
    uint64_t time_ps;
    uint64_t state;        /* private 64-bit application state */
    uint64_t a, b;         /* ordinary optional task inputs (zero if unconnected) */
    uint64_t param;
    uint32_t irq_pending, irq_level;
} JemTaskInput;
typedef struct {
    uint32_t operation;
    uint32_t address;
    uint32_t value;
    uint32_t reserved;     /* must remain zero */
    uint64_t delay_ps;     /* for JEM_WAIT only */
    uint64_t state;        /* committed private application state */
    uint64_t output;       /* normal digital output to the graph */
} JemTaskOutput;
/* Required symbol for processor_mmio blocks. Output struct starts zeroed
 * except state and output, which carry previous values.
 * Return normally; the next dispatch occurs only after request completion.
 */
void jem_task(const JemTaskInput *in, JemTaskOutput *out);
/* Optional checkpoint contract. Model owns its serialization, no pointers.
 * All three symbols must be exported; return 0 on success. Maximum 1 MiB.
 * Pure callbacks can instead declare checkpoint="stateless" in project params.
 */
size_t jem_state_size(void);
int jem_save_state(void *buffer, size_t size);
int jem_load_state(const void *buffer, size_t size);
#endif
