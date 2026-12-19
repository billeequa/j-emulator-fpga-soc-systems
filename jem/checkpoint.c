/* Explicit, pointer-free state words at a settled event boundary.
 * Layout is an internal versioned ABI; Python pins the engine and model hash.
 * Save all storage, not just port values: FIFO indices, held inputs, RNG,
 * fractional clocks, filters and stream pipeline buffers are all consequential.
 */
size_t jem_checkpoint_words(Sim *s){
    size_t total=1;
    for(size_t i=0;i<s->n;i++){
        if(s->storage[i].depth>SIZE_MAX-total-9)return 0;
        total+=9+s->storage[i].depth;
    }
    return total;
}
int jem_checkpoint(Sim *s,uint64_t *out,size_t n,int restore){
    if(n!=jem_checkpoint_words(s)||!n||s->bad!=SIZE_MAX)return -1;
    if(restore){
        /* Validate shape, monotonic event times and memory index ranges first.
         * Word contents are trusted checkpoint data, not a sandbox format. */
        if(out[0]==UINT64_MAX)return -1;
        size_t at=1;
        for(size_t i=0;i<s->n;i++){
            Storage *m=&s->storage[i];
            uint64_t *p=out+at;
            if((p[0]&s->nodes[i].mask)!=p[0]||
               (p[1]!=UINT64_MAX&&p[1]<out[0])||p[5]>SIZE_MAX||p[6]>SIZE_MAX||p[7]>SIZE_MAX||
               p[8]>1||(m->depth&&(p[5]>=m->depth||p[6]>=m->depth))||
               (!m->depth&&(p[5]||p[6]))||
               (s->nodes[i].kind==FIFO&&p[7]>m->depth)||
               (s->nodes[i].is_real&&!isfinite(real(p[0]))))return -1;
            at+=9+m->depth;
        }
        s->time=out[0];
    }else out[0]=s->time;
    size_t at=1;
    for(size_t i=0;i<s->n;i++){
        Storage *m=&s->storage[i];uint64_t *p=out+at;
        if(restore){
            s->v[i]=p[0];s->next[i]=p[1];m->aux=p[2];m->held_a=p[3];m->held_b=p[4];
            m->read=(size_t)p[5];m->write=(size_t)p[6];m->count=(size_t)p[7];s->dirty[i]=(unsigned char)p[8];
            if(m->depth)memcpy(m->words,p+9,m->depth*sizeof(uint64_t));
            s->rise[i]=0;s->staged[i]=0;
        }else{
            p[0]=s->v[i];p[1]=s->next[i];p[2]=m->aux;p[3]=m->held_a;p[4]=m->held_b;
            p[5]=m->read;p[6]=m->write;p[7]=m->count;p[8]=s->dirty[i];
            if(m->depth)memcpy(p+9,m->words,m->depth*sizeof(uint64_t));
        }
        at+=9+m->depth;
    }
    return 0;
}
size_t jem_storage_depth(Sim *s,size_t i){return i<s->n?s->storage[i].depth:0;}
/* Bounded, side-effect-free debugger page, independent of total state size. */
size_t jem_inspect_state(Sim *s,size_t i,size_t offset,size_t limit,uint64_t *out){
    if(i>=s->n)return 0;
    Storage *m=&s->storage[i];
    out[0]=s->v[i];out[1]=s->next[i];out[2]=m->aux;out[3]=m->held_a;out[4]=m->held_b;
    out[5]=m->read;out[6]=m->write;out[7]=m->count;
    size_t count=offset<m->depth?m->depth-offset:0;
    if(count>limit)count=limit;
    if(count)memcpy(out+8,m->words+offset,count*sizeof(uint64_t));
    return count;
}
