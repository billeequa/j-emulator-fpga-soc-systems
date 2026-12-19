#include "jem.h"
/* General register configuration, readback and status polling. */
#include "control_bus_regs.h"
#define CONTROL JEM_CONTROL_BUS_CONTROL_ADDR
#define STATUS  JEM_CONTROL_BUS_LATCHED_ADDR
#define ACK     JEM_CONTROL_BUS_FLAGS_ADDR
void jem_task(const JemTaskInput *in, JemTaskOutput *out) {
    if (in->status!=JEM_OK) {
        out->output=0xffu;
        out->operation=JEM_HALT;
        return;
    }
    switch(in->state) {
        case 0:
            out->operation=JEM_WRITE; out->address=CONTROL; out->value=42u;
            out->state=1;
            break;
        case 1:
            out->operation=JEM_READ; out->address=CONTROL;out->state=2;
            break;
        case 2:
            out->output=in->data;
            out->operation=JEM_READ;out->address=STATUS;out->state=3;
            break;
        case 3:
            out->operation=JEM_WRITE;out->address=ACK;out->value=3u;out->state=4;
            break;
        default:
            out->operation=JEM_HALT;
            break;
    }
}
