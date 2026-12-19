/* Optional evaluation counters and sparse timing. Counts are exact;
 * sampled wall time covers compute(), not scheduler traversal, settling
 * commits or observer work. TIME_UTC is portable but not monotonic. */
static uint64_t elapsed_ns(struct timespec a,struct timespec b){
    if(b.tv_sec<a.tv_sec||(b.tv_sec==a.tv_sec&&b.tv_nsec<a.tv_nsec))return 0;
    return (uint64_t)(b.tv_sec-a.tv_sec)*UINT64_C(1000000000)+(uint64_t)(b.tv_nsec-a.tv_nsec);
}
static uint64_t evaluate(Sim *s,size_t i){
    if(!s->profile)return compute(s,i);
    Profile *p=&s->profile[i];
    uint64_t count=++p->calls;
    /* Sample first, then every 64th evaluation; no per-call clock syscall. */
    if((count-1)%64)return compute(s,i);
    struct timespec a,b;
    int valid=timespec_get(&a,TIME_UTC);
    uint64_t v=compute(s,i);
    if(valid&&timespec_get(&b,TIME_UTC)){
        if(b.tv_sec>a.tv_sec||(b.tv_sec==a.tv_sec&&b.tv_nsec>=a.tv_nsec)){
            p->samples++;p->wall_ns+=elapsed_ns(a,b);
        }
    }
    return v;
}
int jem_profile_start(Sim *s){
    free(s->profile);s->profile=calloc(s->n?s->n:1,sizeof(Profile));
    return s->profile?0:-1;
}
void jem_profile_read(Sim *s,size_t i,Profile *out){
    *out=(s->profile&&i<s->n)?s->profile[i]:(Profile){0,0,0};
}
void jem_profile_stop(Sim *s){free(s->profile);s->profile=NULL;}
