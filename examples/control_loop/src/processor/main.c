/* Independent host C application, scheduled at the virtual processor clock. */
#include "jem.h"
void jem_task(const JemTaskInput *in,JemTaskOutput *out){
    switch(in->state){
    case 0: out->operation=JEM_WRITE;out->address=0x1000;out->value=12288;break; /* Kp=.75, Q2.14 */
    case 1: out->operation=JEM_WAIT;out->delay_ps=1500000;break;
    case 2: out->operation=JEM_WRITE;out->address=0x1004;out->value=8192;break; /* setpoint=.5 */
    case 3: out->operation=JEM_READ;out->address=0x1000;break;
    default: out->output=in->data;out->operation=JEM_HALT;return;
    }
    out->state=in->state+1;
}
