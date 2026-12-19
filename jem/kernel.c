/* Standalone deterministic event kernel. Digital values are raw bit vectors. */
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <limits.h>
#include <float.h>
#include <time.h>
_Static_assert(sizeof(double)==8 && DBL_MANT_DIG==53 && DBL_MAX_EXP==1024, "binary64 required");
enum { CONST, CLOCK, COUNTER, REG, ADD, XOR, AND, OR, NOT, MUL, CALLBACK,
       CLOCKED_CALLBACK, REAL_CONST, REAL_ADD, REAL_GAIN, INTEGRATOR, ADC, DAC, REAL_CALLBACK, REAL_CLOCKED_CALLBACK, MMIO_REGISTER, MMIO_TASK, REG_ENABLE, RESERVED23, SHIFT_LEFT, SHIFT_RIGHT, RESET_REGISTER, RESET_COUNTER, RAM, FIFO, FIFO_STATUS, SUB, PASS_B, MUX, EQ, LT, SLICE, CONCAT, ZERO_EXT, SIGN_EXT, ACCUM, MAC, SHIFT_REG, SYNC, ROM, PWM, EDGE, POWER_RESET, REAL_MUL, REAL_SUB, LINEAR_STATE, ODE, EXPR, FIR, SIGNED_LT, STATE_SPACE, STATE_VIEW, GENERATOR, WAVEFORM, MODULATOR, NOISE, REAL_DELAY, REAL_FIR, SAMPLED_ADC, SAMPLED_DAC, REAL_CLIP, REAL_SIN, REAL_COS, REAL_HYPOT, REAL_ATAN2, IQ_MULTIPLY, IQ_ROTATE, IQ_CONJUGATE, IQ_POLAR, IQ_CARTESIAN, RF_VIEW, TCP_EDGE, TCP_VIEW, REAL_IIR, FIXED, FIXED_VIEW, STREAM, STREAM_VIEW };
typedef uint64_t (*Callback)(uint64_t,uint64_t,uint64_t,uint64_t,uint64_t);
typedef uint64_t (*TaskCallback)(uint64_t,uint64_t,uint64_t,uint64_t,uint64_t,uint64_t,uint64_t);
typedef uint64_t (*ExprCallback)(const uint64_t *);
typedef void (*ExternalCallback)(const uint64_t *,uint64_t,uint64_t *);
typedef double (*RealCallback)(double,double,uint64_t,double,double);
typedef struct {
    int kind, a, b, clk, c, d, input_width, frac_bits, is_real;
    uint64_t mask, init, param, period, first, half, half_rem, half_den, first_rem;
    Callback fn;
    RealCallback real_fn;
    TaskCallback task_fn;
    ExprCallback expr_fn;
    const uint64_t *table;
    double coefficient;
    ExternalCallback external;
    int reset, enable, clk2;
} Node;
#include "storage.c"
typedef struct {uint64_t calls,samples,wall_ns;} Profile;
typedef struct {
    size_t n;
    Node *nodes;
    uint64_t *v, *staged, *next;
    unsigned char *rise,*dirty;
    size_t *timed,*clocked,*models,*offsets,*dependents;
    size_t timed_count,clocked_count,model_count,bad;
    uint64_t bad_time;
    int incremental;
    uint64_t time;
    size_t *order;
    size_t count;
    Storage *storage;
    Profile *profile;
} Sim;
static double real(uint64_t u) { double d; memcpy(&d,&u,8); return d; }
static uint64_t bits(double d) { uint64_t u; memcpy(&u,&d,8); return u; }
static uint64_t value(Sim *s,int i) { return i<0 ? 0 : s->v[i]; }
#include "ip.c"
static int sampled_model(int k){return k==INTEGRATOR||k==LINEAR_STATE||k==ODE||k==STATE_SPACE;}
static void acquire(Sim *s,size_t i){Node *n=&s->nodes[i];s->storage[i].held_a=value(s,n->a);s->storage[i].held_b=value(s,n->b);}
#include "dynamics.c"
static void mark(Sim *s,size_t i);
#include "rf.c"
#include "fixed.c"
#include "stream.c"
static int fires(Sim *s,const Node *n){return s->rise[n->clk]||(n->clk2>=0&&s->rise[n->clk2]);}
static uint64_t jittered(Node *n,Storage *m,uint64_t ideal){
    if(!n->param)return ideal;
    uint64_t j=n->param,offset=mix64(n->table[0]+UINT64_C(0x9e3779b97f4a7c15)*++m->count)%(2*j+1);
    uint64_t base=ideal-j;
    return UINT64_MAX-base<=offset?UINT64_MAX:base+offset;
}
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
        case GENERATOR: case WAVEFORM: case MODULATOR: case NOISE: case REAL_DELAY: case REAL_FIR:
        case SAMPLED_ADC: case SAMPLED_DAC: case REAL_IIR: case REAL_CLIP: case REAL_SIN: case REAL_COS:
        case REAL_HYPOT: case REAL_ATAN2: case IQ_MULTIPLY: case IQ_ROTATE: case IQ_CONJUGATE:
        case IQ_POLAR: case IQ_CARTESIAN:return rf_compute(s,i,a,b,old);
        case FIXED:return fixed_compute(s,i,a,b);
        case STREAM:return stream_compute(s,i);
        case STREAM_VIEW:return s->storage[n->a].words[p];
        case FIXED_VIEW:return (s->storage[n->a].held_a>>p)&1;
        case RF_VIEW:return s->storage[n->a].held_a;
        case TCP_EDGE:n->external(s->v,s->time,s->storage[i].words);return s->storage[i].words[0];
        case TCP_VIEW:return s->storage[n->a].words[p];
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
        case INTEGRATOR: return dynamics_compute(s,i,a,b,old);
        case DAC: return bits((double)a*real(p));
        case ADC: {
            double d=real(a)/real(p);
            if (!(d>0)) return 0;
            if (d>=(double)n->mask) return n->mask;
            double whole=floor(d);
            return (uint64_t)whole+(d-whole>=0.5);
        }
        default: return old;
    }
}
#include "profile.c"
static void mark(Sim *s,size_t i) {
    for(size_t k=s->offsets[i];k<s->offsets[i+1];k++)s->dirty[s->dependents[k]]=1;
}
static uint64_t checked(Sim *s,size_t i,uint64_t v) {
    if(s->nodes[i].is_real && !isfinite(real(v)) && s->bad==SIZE_MAX){
        s->bad=i;s->bad_time=s->time;
    }
    return v;
}
static void update(Sim *s,size_t i,uint64_t v) {
    if(s->v[i]!=v){s->v[i]=v;mark(s,i);}
}
static void settle(Sim *s) {
    for(size_t k=0;k<s->count;k++){
        size_t i=s->order[k];
        int kind=s->nodes[i].kind;
        /* Imported algebraic models can depend on virtual time. */
        if(!s->incremental||s->dirty[i]||kind==CALLBACK||kind==REAL_CALLBACK||kind==GENERATOR||kind==WAVEFORM){
            s->dirty[i]=0;
            update(s,i,checked(s,i,evaluate(s,i)&s->nodes[i].mask));
        }
    }
}
void jem_free(Sim *s) {
    if (!s) return;
    if(s->storage){for(size_t i=0;i<s->n;i++)free(s->storage[i].words);free(s->storage);}
    free(s->nodes); free(s->v); free(s->staged); free(s->next);
    free(s->rise);free(s->dirty);free(s->timed);free(s->clocked);free(s->models);
    free(s->offsets);free(s->dependents);free(s->order);free(s->profile);free(s);
}
Sim *jem_create(const Node *nodes,size_t n,const size_t *order,size_t count,const size_t *offsets,const size_t *dependents) {
    Sim *s=calloc(1,sizeof *s);
    if (!s) return NULL;
    s->n=n; s->count=count;s->bad=SIZE_MAX;s->incremental=1;
    size_t cap=n?n:1;
    s->nodes=malloc(cap*sizeof(Node)); s->v=calloc(cap,sizeof(uint64_t));
    s->staged=calloc(cap,sizeof(uint64_t)); s->next=malloc(cap*sizeof(uint64_t));
    s->rise=calloc(cap,1); s->storage=calloc(cap,sizeof(Storage)); s->order=malloc((count?count:1)*sizeof(size_t));
    s->dirty=malloc(cap);s->timed=malloc(cap*sizeof(size_t));s->clocked=malloc(cap*sizeof(size_t));s->models=malloc(cap*sizeof(size_t));
    s->offsets=malloc((n+1)*sizeof(size_t));s->dependents=malloc((offsets[n]?offsets[n]:1)*sizeof(size_t));
    if(!s->dirty||!s->timed||!s->clocked||!s->models||!s->offsets||!s->dependents){jem_free(s);return NULL;}
    memcpy(s->offsets,offsets,(n+1)*sizeof(size_t));
    if(offsets[n])memcpy(s->dependents,dependents,offsets[n]*sizeof(size_t));
    memset(s->dirty,1,cap);
    if (!s->nodes||!s->v||!s->staged||!s->next||!s->rise||!s->order||!s->storage) { jem_free(s); return NULL; }
    memcpy(s->nodes,nodes,n*sizeof(Node)); memcpy(s->order,order,count*sizeof(size_t));
    for(size_t i=0;i<n;i++) {
        s->v[i]=nodes[i].init&nodes[i].mask;
        if(nodes[i].kind==SYNC)s->storage[i].aux=s->v[i];
        if(nodes[i].kind==RAM || nodes[i].kind==FIFO || nodes[i].kind==FIR || nodes[i].kind==STATE_SPACE || nodes[i].kind==REAL_DELAY || nodes[i].kind==REAL_FIR || nodes[i].kind==REAL_IIR || nodes[i].kind==SAMPLED_ADC || nodes[i].kind==SAMPLED_DAC || nodes[i].kind==TCP_EDGE || nodes[i].kind==FIXED || nodes[i].kind==STREAM) {
            s->storage[i].depth=(size_t)nodes[i].param;
            s->storage[i].words=calloc(s->storage[i].depth?s->storage[i].depth:1,sizeof(uint64_t));
            if(!s->storage[i].words){jem_free(s);return NULL;}
            if(nodes[i].kind==STREAM)stream_reset(&s->nodes[i],&s->storage[i]);
            if(nodes[i].kind==STATE_SPACE){size_t dim=s->storage[i].depth;memcpy(s->storage[i].words,nodes[i].table+dim*dim+dim,dim*sizeof(uint64_t));}
        }
        s->next[i]=UINT64_MAX;
        if(nodes[i].kind==CLOCK||nodes[i].kind==POWER_RESET){
            s->timed[s->timed_count++]=i;s->next[i]=nodes[i].first;
            if(nodes[i].kind==CLOCK){
                s->storage[i].aux=nodes[i].first_rem;s->storage[i].held_a=nodes[i].first;
                s->next[i]=jittered(&s->nodes[i],&s->storage[i],nodes[i].first);
            }
        }
        if(nodes[i].kind==WAVEFORM){
            const uint64_t *p=nodes[i].table;
            size_t first=p[0]==0?1:0;
            s->timed[s->timed_count++]=i;s->storage[i].aux=first;
            if(first<nodes[i].param)s->next[i]=p[2*first];
        }
        if(nodes[i].clk>=0)s->clocked[s->clocked_count++]=i;
        if(sampled_model(nodes[i].kind))s->models[s->model_count++]=i;
    }
    settle(s);
    for(size_t i=0;i<n;i++){checked(s,i,s->v[i]);if(sampled_model(nodes[i].kind))acquire(s,i);}
    return s;
}
uint64_t jem_time(Sim *s) { return s->time; }
uint64_t jem_value(Sim *s,size_t i) { return s->v[i]; }
uint64_t jem_next(Sim *s) {
    uint64_t t=UINT64_MAX;
    for(size_t k=0;k<s->timed_count;k++){size_t i=s->timed[k];if(s->next[i]<t)t=s->next[i];}
    return t;
}
/* Sample all rising-edge blocks against old register values; commit together. */
static int step_at(Sim *s,uint64_t limit,uint64_t t) {
    if(limit<s->time) return -1;
    if(t==UINT64_MAX||t>limit) { s->time=limit; settle(s); return 0; }
    s->time=t;int any_rise=0;
    for(size_t k=0;k<s->timed_count;k++){
        size_t i=s->timed[k];s->rise[i]=0;
        if(s->next[i]!=t)continue;
        Node *n=&s->nodes[i];
        if(n->kind==WAVEFORM){
            uint64_t k=++s->storage[i].aux;
            s->next[i]=k<n->param?n->table[2*k]:UINT64_MAX;
            continue;
        }
        update(s,i,s->v[i]^1);
        if(n->kind==POWER_RESET){s->next[i]=UINT64_MAX;continue;}
        s->rise[i]=(unsigned char)s->v[i];any_rise|=s->rise[i];
        uint64_t d=n->half,rem=n->half_rem,*carry=&s->storage[i].aux;
        /* Maintain the exact fractional remainder without overflowing addition. */
        if(rem && *carry>=n->half_den-rem){*carry-=n->half_den-rem;d++;}
        else *carry+=rem;
        if(!n->param)s->next[i]=UINT64_MAX-t<=d?UINT64_MAX:t+d;
        else {
            uint64_t ideal=s->storage[i].held_a;
            if(UINT64_MAX-ideal<=d)s->next[i]=UINT64_MAX;
            else {s->storage[i].held_a=ideal+d;s->next[i]=jittered(n,&s->storage[i],ideal+d);}
        }
    }
    settle(s);
    if(any_rise)for(size_t k=0;k<s->clocked_count;k++){
        size_t i=s->clocked[k];Node *n=&s->nodes[i];
        if(fires(s,n)){
            s->staged[i]=checked(s,i,evaluate(s,i)&n->mask);
            /* These have observable storage beyond the primary output. */
            if(n->kind==FIFO||n->kind==STATE_SPACE||n->kind==SAMPLED_ADC||n->kind==TCP_EDGE)mark(s,i);
        }
    }
    if(any_rise)for(size_t k=0;k<s->clocked_count;k++){
        size_t i=s->clocked[k];
        if(fires(s,&s->nodes[i]))update(s,i,s->staged[i]);
    }
    settle(s);
    /* Sample the settled drives for the next numerical interval. */
    if(any_rise)for(size_t k=0;k<s->model_count;k++){
        size_t i=s->models[k];
        if(s->rise[s->nodes[i].clk])acquire(s,i);
    }
    return 1;
}
int jem_step(Sim *s,uint64_t limit){return step_at(s,limit,jem_next(s));}
int jem_set(Sim *s,size_t i,uint64_t v) {
    int k=s->nodes[i].kind;
    if(k!=CONST && k!=REAL_CONST) return -1;
    update(s,i,v&s->nodes[i].mask);settle(s);
    for(size_t k=0;k<s->model_count;k++){size_t j=s->models[k];if(s->storage[j].aux==s->time)acquire(s,j);}
    return 0;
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
    update(s,i,v&s->nodes[i].mask); settle(s); return 0;
}

uint64_t jem_memory_word(Sim *s,size_t i,size_t address) {
    if(i>=s->n || address>=s->storage[i].depth)return 0;
    return s->storage[i].words[address];
}

/* Sticky numerical failure, including intermediate native batch timestamps. */
size_t jem_bad(Sim *s){return s->bad;}
uint64_t jem_bad_time(Sim *s){return s->bad_time;}
void jem_incremental(Sim *s,int enabled){s->incremental=enabled;}
#include "batch.c"
#include "checkpoint.c"
