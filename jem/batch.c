/* Native bounded batch with an exclusive host synchronization barrier. */
typedef struct {uint64_t events,edges,rows;} BatchResult;

/* trace capacity is in rows of (time, raw value per requested signal).
 * clock < 0: run through end inclusive. Otherwise stop at wanted rising edges.
 * No intermediate hardware cycle is skipped.
 */
int jem_batch(Sim *s,uint64_t end,uint64_t budget,int clock,uint64_t wanted,
              const size_t *indices,size_t probes,uint64_t *trace,size_t capacity,
              uint64_t host_time,const size_t *host_clocks,size_t host_count,
              BatchResult *out){
    *out=(BatchResult){0,0,0};
    if(end<s->time)return -1;
    while((clock<0?s->time<end:out->edges<wanted) && out->events<budget &&
          (!capacity||out->rows<capacity)){
        uint64_t next=jem_next(s);
        if(clock>=0&&next==UINT64_MAX)return 2;
        uint64_t target=clock>=0?next:end;
        uint64_t t=target<next?target:next;
        /* A bus completion must precede coincident native sampling. Any
         * rising host clock also transfers the complete timestamp to Python.
         * No synthetic t-1 event and no skipped falling/fast edges. */
        if(t>=host_time)return 3;
        for(size_t k=0;k<host_count;k++){
            size_t h=host_clocks[k];
            if(s->next[h]==t&&!s->v[h])return 3;
        }
        uint64_t old=clock<0?0:s->v[clock];
        if(step_at(s,target,next)<0)return -1;
        out->events++;
        if(s->bad!=SIZE_MAX)return -2;
        if(clock>=0&&!old&&s->v[clock])out->edges++;
        if(capacity){
            uint64_t *row=trace+out->rows*(probes+1);
            row[0]=s->time;
            for(size_t p=0;p<probes;p++)row[p+1]=s->v[indices[p]];
            out->rows++;
        }
    }
    return 0;
}
