/* Native standard IP operations. Included by kernel.c. */
static uint64_t sign_extend(uint64_t a,unsigned width) {
    if(width>=64)return a;
    return (a & (UINT64_C(1)<<(width-1)))?a|(~UINT64_C(0)<<width):a;
}
static uint64_t arithmetic_shift(uint64_t a,unsigned shift) {
    if(!shift)return a;
    return (a>>shift)|((a>>63)?~UINT64_C(0)<<(64-shift):0);
}
static uint64_t fir_edge(Node *n,Storage *m,uint64_t input) {
    m->words[m->write]=sign_extend(input,n->input_width);
    uint64_t acc=0;size_t at=m->write;
    for(size_t k=0;k<m->depth;k++){
        acc+=m->words[at]*n->table[k];
        at=at?at-1:m->depth-1;
    }
    m->write=(m->write+1)%m->depth;
    return arithmetic_shift(acc,n->frac_bits);
}
static uint64_t ip_compute(Sim *s,size_t i,uint64_t a,uint64_t b,uint64_t p,uint64_t old) {
    Node *n=&s->nodes[i];
    Storage *m=&s->storage[i];
    uint64_t saved=m->aux;
    switch(n->kind) {
        case MUX: return value(s,n->c)?b:a;
        case EQ: return a==b;
        case LT: return a<b;
        case SLICE: return a>>p;
        case CONCAT: return (a<<p)|b;
        case ZERO_EXT: return a;
        case SIGN_EXT: return sign_extend(a,p);
        case SIGNED_LT: {uint64_t sign=UINT64_C(1)<<(n->input_width-1);return (a^sign)<(b^sign);}
        case ACCUM: return old+a;
        case MAC: return value(s,n->c)?n->init:old+a*b;
        case SHIFT_REG: return (old<<1)|a;
        case SYNC: m->aux=a;return saved;
        case ROM: return a<p?n->table[a]:0;
        case PWM: m->aux=(saved+1)%p; return saved<a;
        case EDGE: m->aux=a;return a&&!saved;
        case FIR: return fir_edge(n,m,a);
        default:return old;
    }
}
