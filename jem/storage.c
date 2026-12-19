/* Included by kernel.c; memory state belongs to a simulator instance. */
typedef struct {
    uint64_t *words;
    uint64_t aux, held_a, held_b;
    size_t read, write, count, depth;
} Storage;

static uint64_t ram_edge(Storage *m, uint64_t data, uint64_t wa,
                         uint64_t ra, uint64_t we, uint64_t mask) {
    /* Read-first synchronous RAM. Out-of-range reads return zero.
       Writes outside the modeled depth are ignored. */
    uint64_t out=ra<m->depth?m->words[ra]:0;
    if(we && wa<m->depth)m->words[wa]=data&mask;
    return out;
}
static uint64_t fifo_edge(Storage *m,uint64_t data,uint64_t push,
                          uint64_t pop,uint64_t old,uint64_t mask) {
    int take=pop && m->count>0;
    int put=push && (m->count<m->depth || take);
    uint64_t out=old;
    if(take){out=m->words[m->read];m->read=(m->read+1)%m->depth;--m->count;}
    if(put){m->words[m->write]=data&mask;m->write=(m->write+1)%m->depth;++m->count;}
    return out;
}
