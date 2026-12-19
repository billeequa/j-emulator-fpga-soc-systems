/* Exact integer Q arithmetic without compiler-specific wide integer types.
 * Signed magnitude prevents implementation-defined signed shifts/overflow.
 * Configuration proves FIR and PI accumulator bounds before execution. */
typedef struct { uint64_t mag; int neg; } Qint;
enum { Q_BITS,Q_CAST,Q_FROM_REAL,Q_TO_REAL,Q_ADD,Q_SUB,Q_MUL,Q_DIV,Q_NEG,Q_ABS,Q_FIR,Q_PI,Q_SQRT,Q_IIR };
enum { Q_OVER=1,Q_INEXACT=2,Q_ZERO=4,Q_VALID=8,Q_DOMAIN=16 };
static unsigned qw(uint64_t f){return f&255;}
static unsigned qf(uint64_t f){return (f>>8)&255;}
static int qs(uint64_t f){return (f>>16)&1;}
static uint64_t qmask(uint64_t f){return (UINT64_C(1)<<qw(f))-1;}
static Qint qdecode(uint64_t v,uint64_t f){
    v&=qmask(f);
    if(qs(f)&&(v&(UINT64_C(1)<<(qw(f)-1))))return (Qint){(UINT64_C(1)<<qw(f))-v,1};
    return (Qint){v,0};
}
static Qint qadd(Qint a,Qint b){
    if(a.neg==b.neg)return (Qint){a.mag+b.mag,a.neg};
    if(a.mag>=b.mag)return (Qint){a.mag-b.mag,a.neg};
    return (Qint){b.mag-a.mag,b.neg};
}
static Qint qmul(Qint a,Qint b){return (Qint){a.mag*b.mag,a.neg^b.neg};}
static uint64_t qlimit(uint64_t f,int neg){
    if(neg)return qs(f)?UINT64_C(1)<<(qw(f)-1):0;
    return (UINT64_C(1)<<(qw(f)-qs(f)))-1;
}
static int qover(Qint a,uint64_t f){return a.mag>qlimit(f,a.neg);}
static uint64_t qword(Qint a,uint64_t f,int wrap,int big,unsigned *flags){
    if(big||qover(a,f)){*flags|=Q_OVER;if(!wrap)a.mag=qlimit(f,a.neg);}
    return (a.neg?UINT64_C(0)-a.mag:a.mag)&qmask(f);
}
static int qround(uint64_t rem,uint64_t den,uint64_t quotient,int neg,unsigned rounding){
    if(!rem)return 0;
    if(rounding==2)return neg;
    if(rounding==1)return 0;
    return rem>den-rem||(rem==den-rem&&(quotient&1));
}
static Qint qright(Qint a,unsigned shift,unsigned rounding,unsigned *flags){
    if(!shift)return a;
    if(shift>=64){
        uint64_t half=UINT64_C(1)<<63;
        if(a.mag)*flags|=Q_INEXACT;
        a.mag=(rounding==2&&a.neg&&a.mag)||(rounding==0&&shift==64&&a.mag>half);
        return a;
    }
    uint64_t den=UINT64_C(1)<<shift,rem=a.mag&(den-1);
    a.mag>>=shift;
    if(rem)*flags|=Q_INEXACT;
    a.mag+=qround(rem,den,a.mag,a.neg,rounding);
    return a;
}
static uint64_t qconvert(Qint a,int shift,uint64_t f,unsigned rounding,int wrap,unsigned *flags){
    int big=0;
    if(shift<0)a=qright(a,(unsigned)-shift,rounding,flags);
    else if(shift>0){
        big=a.mag!=0&&(shift>=64||a.mag>(UINT64_MAX>>shift));
        a.mag=shift>=64?0:a.mag<<shift;
    }
    return qword(a,f,wrap,big,flags);
}
static uint64_t qdivide(Qint a,Qint b,int shift,uint64_t f,unsigned rounding,int wrap,unsigned *flags){
    Qint q={0,a.neg^b.neg};
    if(!b.mag){*flags|=Q_ZERO;return 0;}
    if(shift<0){b.mag<<=-shift;shift=0;} /* at most 32-bit denominator and 32-bit shift */
    uint64_t den=b.mag,rem=a.mag%den; q.mag=a.mag/den;
    int big=0;
    /* Retain low 32 quotient bits, remembering any higher bits. When shifting,
       denominator is at most 32 bits; remainder doubling is exact. */
    for(int k=0;k<shift;k++){
        big|=(q.mag>>31)!=0;q.mag=(q.mag<<1)&UINT32_MAX;
        rem<<=1;if(rem>=den){rem-=den;q.mag++;}
    }
    if(rem)*flags|=Q_INEXACT;
    q.mag+=qround(rem,den,q.mag,q.neg,rounding);
    return qword(q,f,wrap,big,flags);
}
static uint64_t qreal(double x,uint64_t f,unsigned rounding,int wrap,unsigned *flags){
    if(!isfinite(x)){*flags|=Q_OVER;return 0;}
    int neg=x<0;double mag=fabs(x),scaled=ldexp(mag,(int)qf(f));
    int big=!isfinite(scaled)||scaled>=0x1p53;
    if(big){
        /* Large binary64 integers are exact multiples of a power of two. */
        scaled=ldexp(fmod(mag,ldexp(1.0,(int)qw(f)-(int)qf(f))),(int)qf(f));
    }
    double whole=floor(scaled),rem=scaled-whole;
    uint64_t q=(uint64_t)whole;
    if(rem)*flags|=Q_INEXACT;
    if(rounding==2&&neg&&rem>0)q++;
    else if(rounding==0&&(rem>0.5||(rem==0.5&&(q&1))))q++;
    return qword((Qint){q,neg},f,wrap,big,flags);
}
static uint64_t qsqrt(Qint a,int shift,uint64_t f,unsigned rounding,int wrap,unsigned *flags){
    if(a.neg&&a.mag){*flags|=Q_DOMAIN;return 0;}
    uint64_t integer=a.mag,fraction=0,den=1,r=0,rem=0;
    if(shift<0){den=UINT64_C(1)<<-shift;fraction=integer&(den-1);integer>>=-shift;shift=0;}
    /* At most 96 radicand bits, 48 result bits. Consume bit-pairs without
       constructing a >64-bit shifted radicand. */
    for(int k=(32+shift+1)/2-1;k>=0;k--){
        unsigned pair=0;
        for(int j=1;j>=0;j--){
            int bit=2*k+j-shift;
            pair=2*pair+(bit>=0&&bit<32?(unsigned)((integer>>bit)&1):0);
        }
        rem=(rem<<2)|pair;r<<=1;
        uint64_t trial=2*r+1;
        if(rem>=trial){rem-=trial;r++;}
    }
    if(rem||fraction)*flags|=Q_INEXACT;
    if(rounding==0&&(rem>r||(rem==r&&(4*fraction>den||(4*fraction==den&&(r&1))))))r++;
    return qword((Qint){r,0},f,wrap,0,flags);
}
static uint64_t fixed_compute(Sim *s,size_t i,uint64_t av,uint64_t bv){
    Node *n=&s->nodes[i];Storage *m=&s->storage[i];const uint64_t *t=n->table;
    uint64_t f=t[1],af=t[2],bf=t[3],out=0;unsigned round=t[4],wrap=t[5],flags=Q_VALID;
    unsigned delay=t[6]?t[6]-1:0,taps=t[7];
    if(n->clk>=0&&value(s,n->reset)){
        memset(m->words,0,m->depth*sizeof *m->words);m->aux=m->held_a=m->held_b=0;m->read=m->write=m->count=0;
        mark(s,i);return n->init;
    }
    if(n->clk>=0&&n->enable>=0&&!value(s,n->enable))return s->v[i];
    Qint a=qdecode(av,af),b=qdecode(bv,bf),z=a;int frac=qf(af);
    switch(t[0]){
    case Q_BITS:out=av;break;
    case Q_FROM_REAL:out=qreal(real(av),f,round,wrap,&flags);break;
    case Q_TO_REAL:out=bits(ldexp(a.neg?-(double)a.mag:(double)a.mag,-frac));break;
    case Q_ADD:case Q_SUB:
        if(t[0]==Q_SUB)b.neg^=1;
        if(qf(bf)>(unsigned)frac){a.mag<<=qf(bf)-frac;frac=qf(bf);}
        else b.mag<<=frac-qf(bf);
        z=qadd(a,b);break;
    case Q_MUL:z=qmul(a,b);frac+=qf(bf);break;
    case Q_DIV:out=qdivide(a,b,(int)qf(f)+(int)qf(bf)-frac,f,round,wrap,&flags);break;
    case Q_NEG:z.neg^=1;break;
    case Q_ABS:z.neg=0;break;
    case Q_FIR:{
        unsigned pos=m->aux;uint64_t *history=m->words+delay;
        history[pos]=av;z=(Qint){0,0};
        for(unsigned j=0;j<taps;j++){
            Qint sample=qdecode(history[(pos+taps-j)%taps],af);
            z=qadd(z,qmul(sample,qdecode(t[9+j],t[8])));
        }
        m->aux=(pos+1)%taps;frac+=qf(t[8]);break;
    }
    case Q_SQRT:out=qsqrt(a,2*(int)qf(f)-frac,f,round,wrap,&flags);break;
    case Q_IIR:{
        Qint prior=qdecode(m->aux,af),last=qdecode(m->held_b,af);
        Qint feedback=qmul(last,qdecode(t[11],t[8]));feedback.neg^=1;
        z=qadd(qadd(qmul(a,qdecode(t[9],t[8])),qmul(prior,qdecode(t[10],t[8]))),feedback);
        out=qconvert(z,(int)qf(f)-frac-(int)qf(t[8]),f,round,wrap,&flags);
        m->aux=av;m->held_b=out;break;
    }
    case Q_PI:{
        unsigned shift=qf(af)+qf(bf)-qf(f);
        Qint p=qright(qmul(a,b),shift,round,&flags);
        Qint increment=qright(qmul(a,qdecode(value(s,n->c),bf)),shift,round,&flags);
        Qint old=qdecode(m->aux,f),candidate=qadd(old,increment),sum=qadd(p,candidate);
        /* Conditional integration: hold when increment drives output farther
           outside rails; also bound the stored integral itself. */
        if(qover(sum,f)&&sum.neg==increment.neg&&increment.mag){
            flags|=Q_OVER;sum=qadd(p,old);
        }else {
            m->aux=qword(candidate,f,0,0,&flags);
            sum=qadd(p,qdecode(m->aux,f));
        }
        out=qword(sum,f,0,0,&flags);break;
    }
    default:break; /* cast */
    }
    if(t[0]==Q_CAST||(t[0]>=Q_ADD&&t[0]<=Q_FIR&&t[0]!=Q_DIV))
        out=qconvert(z,(int)qf(f)-frac,f,round,wrap,&flags);
    if(delay){
        uint64_t entry=(out&UINT32_MAX)|((uint64_t)flags<<32);
        uint64_t prior=m->words[m->write];m->words[m->write]=entry;m->write=(m->write+1)%delay;
        out=prior&UINT32_MAX;flags=prior>>32;
        if(!(flags&Q_VALID))out=n->init;
    }
    if(m->held_a!=flags){m->held_a=flags;mark(s,i);}
    return out;
}
