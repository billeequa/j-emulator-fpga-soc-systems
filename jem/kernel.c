/* Standalone deterministic event kernel. Digital values are raw bit vectors. */
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <limits.h>
enum { CONST, CLOCK, COUNTER, REG, ADD, XOR, AND, OR, NOT, MUL, CALLBACK,
       CLOCKED_CALLBACK, REAL_CONST, REAL_ADD, REAL_GAIN, INTEGRATOR, ADC, DAC, REAL_CALLBACK, REAL_CLOCKED_CALLBACK, MMIO_REGISTER, MMIO_TASK, REG_ENABLE, RESERVED23, SHIFT_LEFT, SHIFT_RIGHT, RESET_REGISTER, RESET_COUNTER, RAM, FIFO, FIFO_STATUS, SUB, PASS_B, MUX, EQ, LT, SLICE, CONCAT, ZERO_EXT, SIGN_EXT, ACCUM, MAC, SHIFT_REG, SYNC, ROM, PWM, EDGE, POWER_RESET, REAL_MUL, REAL_SUB, LINEAR_STATE, ODE, EXPR, FIR, SIGNED_LT, STATE_SPACE, STATE_VIEW };
typedef uint64_t (*Callback)(uint64_t,uint64_t,uint64_t,uint64_t,uint64_t);
typedef uint64_t (*TaskCallback)(uint64_t,uint64_t,uint64_t,uint64_t,uint64_t,uint64_t,uint64_t);
typedef uint64_t (*ExprCallback)(const uint64_t *);
typedef double (*RealCallback)(double,double,uint64_t,double,double);
typedef struct {
    int kind, a, b, clk, c, d, input_width, frac_bits;
    uint64_t mask, init, param, period, first;
    Callback fn;
    RealCallback real_fn;
    TaskCallback task_fn;
    ExprCallback expr_fn;
    const uint64_t *table;
    double coefficient;
} Node;
#include "storage.c"
typedef struct {
    size_t n;
    Node *nodes;
    uint64_t *v, *staged, *next;
    unsigned char *rise;
    uint64_t time;
    size_t *order;
    size_t count;
    Storage *storage;
} Sim;
static double real(uint64_t u) { double d; memcpy(&d,&u,8); return d; }
static uint64_t bits(double d) { uint64_t u; memcpy(&u,&d,8); return u; }
static uint64_t value(Sim *s,int i) { return i<0 ? 0 : s->v[i]; }
#include "ip.c"
#include "dynamics.c"
static uint64_t compute(Sim *s,size_t i) {
    Node *n=&s->nodes[i];
    uint64_t a=value(s,n->a), b=value(s,n->b), p=n->param, old=s->v[i];
    switch(n->kind) {
        case ADD: return a+b;
        case SUB: return a-b;
        case PASS_B: return b;
        case XOR: return a^b;
        case AND: return a&b;
        case OR: return a|b;
        case NOT: return ~a;
        case MUL: return a*b;
        case CALLBACK: case CLOCKED_CALLBACK: return n->fn(a,b,s->time,old,p);
        case MMIO_TASK: return n->task_fn(a,b,value(s,n->c),value(s,n->d),s->time,old,p);
        case EXPR: return n->expr_fn(s->v);
        case MUX: case EQ: case LT: case SLICE: case CONCAT: case ZERO_EXT: case SIGN_EXT:
        case ACCUM: case MAC: case SHIFT_REG: case SYNC: case ROM: case PWM: case EDGE: case FIR: case SIGNED_LT:
            return ip_compute(s,i,a,b,p,old);
        case REAL_MUL: return bits(real(a)*real(b));
        case REAL_SUB: return bits(real(a)-real(b));
        case LINEAR_STATE: case ODE: return dynamics_compute(s,i,a,b,old);
        case STATE_SPACE:return state_space_edge(s,i,real(a));
        case STATE_VIEW:return s->storage[n->a].words[p];
        case RAM: return ram_edge(&s->storage[i],a,b,value(s,n->c),value(s,n->d),n->mask);
        case FIFO: return fifo_edge(&s->storage[i],a,b,value(s,n->c),old,n->mask);
        case FIFO_STATUS: {
            Storage *m=&s->storage[n->a];
            return p==0?m->count:p==1?m->count==0:m->count==m->depth;
        }
        case REAL_CALLBACK: case REAL_CLOCKED_CALLBACK: return bits(n->real_fn(real(a),real(b),s->time,real(old),real(p)));
        case COUNTER: return old+p;
        case REG: return a;
        case REG_ENABLE: return b ? a : old;
        case RESET_REGISTER: return b ? n->init : a;
        case RESET_COUNTER: return b ? n->init : old+p;
        case SHIFT_LEFT: return b < 64 ? a << b : 0;
        case SHIFT_RIGHT: return b < 64 ? a >> b : 0;
        case REAL_ADD: return bits(real(a)+real(b));
        case REAL_GAIN: return bits(real(a)*real(p));
        case INTEGRATOR: return bits(real(old)+real(a)*(double)s->nodes[n->clk].period*1e-12);
        case DAC: return bits((double)a*real(p));
        case ADC: {
            double d=real(a)/real(p);
            if (!(d>0)) return 0;
            if (d>=(double)n->mask) return n->mask;
            return (uint64_t)floor(d+0.5);
        }
        default: return old;
    }
}
static void settle(Sim *s) {
    for(size_t k=0;k<s->count;k++) {
        size_t i=s->order[k];
        s->v[i]=compute(s,i)&s->nodes[i].mask;
    }
}
void jem_free(Sim *s) {
    if (!s) return;
    if(s->storage){for(size_t i=0;i<s->n;i++)free(s->storage[i].words);free(s->storage);}
    free(s->nodes); free(s->v); free(s->staged); free(s->next);
    free(s->rise); free(s->order); free(s);
}
Sim *jem_create(const Node *nodes,size_t n,const size_t *order,size_t count) {
    Sim *s=calloc(1,sizeof *s);
    if (!s) return NULL;
    s->n=n; s->count=count;
    size_t cap=n?n:1;
    s->nodes=malloc(cap*sizeof(Node)); s->v=calloc(cap,sizeof(uint64_t));
    s->staged=calloc(cap,sizeof(uint64_t)); s->next=malloc(cap*sizeof(uint64_t));
    s->rise=calloc(cap,1); s->storage=calloc(cap,sizeof(Storage)); s->order=malloc((count?count:1)*sizeof(size_t));
    if (!s->nodes||!s->v||!s->staged||!s->next||!s->rise||!s->order||!s->storage) { jem_free(s); return NULL; }
    memcpy(s->nodes,nodes,n*sizeof(Node)); memcpy(s->order,order,count*sizeof(size_t));
    for(size_t i=0;i<n;i++) {
        s->v[i]=nodes[i].init&nodes[i].mask;
        if(nodes[i].kind==SYNC)s->storage[i].aux=s->v[i];
        if(nodes[i].kind==RAM || nodes[i].kind==FIFO || nodes[i].kind==FIR || nodes[i].kind==STATE_SPACE) {
            s->storage[i].depth=(size_t)nodes[i].param;
            s->storage[i].words=calloc(s->storage[i].depth,sizeof(uint64_t));
            if(!s->storage[i].words){jem_free(s);return NULL;}
            if(nodes[i].kind==STATE_SPACE){size_t dim=s->storage[i].depth;memcpy(s->storage[i].words,nodes[i].table+dim*dim+dim,dim*sizeof(uint64_t));}
        }
        s->next[i]=(nodes[i].kind==CLOCK || nodes[i].kind==POWER_RESET)?nodes[i].first:UINT64_MAX;
    }
    settle(s); return s;
}
uint64_t jem_time(Sim *s) { return s->time; }
uint64_t jem_value(Sim *s,size_t i) { return s->v[i]; }
uint64_t jem_next(Sim *s) {
    uint64_t t=UINT64_MAX;
    for(size_t i=0;i<s->n;i++) if(s->next[i]<t) t=s->next[i];
    return t;
}
/* Sample all rising-edge blocks against old register values; commit together. */
int jem_step(Sim *s,uint64_t limit) {
    if(limit<s->time) return -1;
    uint64_t t=jem_next(s);
    if(t==UINT64_MAX||t>limit) { s->time=limit; settle(s); return 0; }
    s->time=t;
    memset(s->rise,0,s->n);
    for(size_t i=0;i<s->n;i++) if(s->next[i]==t) {
        Node *n=&s->nodes[i]; s->v[i]^=1;
        if(n->kind==POWER_RESET){s->next[i]=UINT64_MAX;continue;}
        s->rise[i]=(unsigned char)s->v[i];
        uint64_t d=s->rise[i]?n->period/2:n->period-n->period/2;
        s->next[i]=UINT64_MAX-t<=d?UINT64_MAX:t+d;
    }
    settle(s);
    memcpy(s->staged,s->v,s->n*sizeof(uint64_t));
    for(size_t i=0;i<s->n;i++) {
        Node *n=&s->nodes[i];
        if(n->clk>=0 && s->rise[n->clk])
            s->staged[i]=compute(s,i)&n->mask;
    }
    memcpy(s->v,s->staged,s->n*sizeof(uint64_t));
    settle(s); return 1;
}
int jem_set(Sim *s,size_t i,uint64_t v) {
    int k=s->nodes[i].kind;
    if(k!=CONST && k!=REAL_CONST) return -1;
    s->v[i]=v&s->nodes[i].mask; settle(s); return 0;
}

/* Synchronize time for due transactions before processing coincident edges.
 * The caller cannot skip any pending native clock events.
 */
int jem_prepare(Sim *s,uint64_t t) {
    if(t<s->time || t>jem_next(s)) return -1;
    s->time=t; settle(s); return 0;
}
int jem_mmio_write(Sim *s,size_t i,uint64_t v) {
    if(i>=s->n || s->nodes[i].kind!=MMIO_REGISTER) return -1;
    s->v[i]=v&s->nodes[i].mask; settle(s); return 0;
}

uint64_t jem_memory_word(Sim *s,size_t i,size_t address) {
    if(i>=s->n || address>=s->storage[i].depth)return 0;
    return s->storage[i].words[address];
}
