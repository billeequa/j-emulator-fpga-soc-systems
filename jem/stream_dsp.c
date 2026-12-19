/* Fixed-point DSP for the ready/valid engine. Included after fixed.c. */
static void cordic(Node *n,uint64_t *o,int put,uint32_t phase){
    const uint64_t *t=n->table,*table=t+ST_COEFF;uint64_t f=t[1];unsigned flags=0;
    /* Reduce phase to +/- quarter turn. Store signed magnitudes without
       implementation-defined unsigned-to-signed conversions. */
    int64_t x=0,y=0,angle=0;
    if(put){
        angle=phase>=UINT32_C(0x80000000)?(int64_t)phase-INT64_C(4294967296):phase;
        o[21]=angle>INT64_C(1073741824)||angle< -INT64_C(1073741824);
        if(o[21])angle+=angle>0?-INT64_C(2147483648):INT64_C(2147483648);
        x=(int64_t)table[0];o[17]=0;o[22]=1;
    }else if(o[22]){
        x=qsmall(o[18],32|(1<<16));y=qsmall(o[19],32|(1<<16));angle=qsmall(o[20],32|(1<<16));
    }else {o[SO_READY]=!o[SO_VALID];return;}
    unsigned j=o[17],end=j+t[8]<t[7]?j+t[8]:t[7];
    for(;j<end;j++){
        int64_t dx=sar64(x,j),dy=sar64(y,j),step=(int64_t)table[j+1];
        if(angle>=0){x-=dy;y+=dx;angle-=step;}else{x+=dy;y-=dx;angle+=step;}
    }
    o[17]=j;o[18]=(uint64_t)x&UINT32_MAX;o[19]=(uint64_t)y&UINT32_MAX;o[20]=(uint64_t)angle&UINT32_MAX;
    if(j==t[7]){
        if(o[21]){x=-x;y=-y;}
        o[SO_DATA]=qconvert(qint64(x),(int)qf(f)-30,f,t[3],t[4],&flags);
        o[SO_Q]=qconvert(qint64(y),(int)qf(f)-30,f,t[3],t[4],&flags);sflags(o,flags);o[SO_VALID]=1;o[22]=0;
    }
    o[SO_READY]=!o[22]&&!o[SO_VALID];
}
static uint64_t cic_integrate(uint64_t *buf,unsigned stages,uint64_t x,uint64_t mask){
    for(unsigned k=0;k<stages;k++){buf[k]=(buf[k]+x)&mask;x=buf[k];}return x;
}
static uint64_t cic_comb(uint64_t *buf,unsigned stages,uint64_t x,uint64_t mask){
    for(unsigned k=0;k<stages;k++){uint64_t prev=buf[k];buf[k]=x;x=(x-prev)&mask;}return x;
}
static void cic_output(Node *n,uint64_t *o,uint64_t x){
    const uint64_t *t=n->table;unsigned flags=0;uint64_t mask=smask(t[10]);int neg=qs(t[2])&&(x&(UINT64_C(1)<<(t[10]-1)));
    Qint q={neg?(UINT64_C(0)-x)&mask:x,neg};
    o[SO_DATA]=qconvert(q,(int)qf(t[1])-(int)qf(t[2]),t[1],t[3],t[4],&flags);
    sflags(o,flags);o[SO_VALID]=1;
}
static void stream_cic(Node *n,uint64_t *o,int put,uint64_t a){
    const uint64_t *t=n->table;uint64_t *buf=o+ST_BUFFER,mask=smask(t[10]);Qint q=qdecode(a,t[2]);
    uint64_t x=(q.neg?UINT64_C(0)-q.mag:q.mag)&mask;
    if(t[0]==ST_DECIM){
        if(put){
            x=cic_integrate(buf,t[7],x,mask);
            if(++o[16]==t[6]){o[16]=0;cic_output(n,o,cic_comb(buf+t[7],t[7],x,mask));}
        }
        o[SO_READY]=!o[SO_VALID];
    }else{
        if(put){o[16]=t[6];o[17]=cic_comb(buf+t[7],t[7],x,mask);}
        if(o[16]&&!o[SO_VALID]){
            x=cic_integrate(buf,t[7],o[17],mask);o[17]=0;o[16]--;cic_output(n,o,x);
        }
        o[SO_READY]=!o[16]&&!o[SO_VALID];
    }
}
static void stream_fir(Node *n,uint64_t *o,int put,uint64_t a){
    const uint64_t *t=n->table;uint64_t *hist=o+ST_BUFFER,size=t[5];
    if(put){o[16]=(o[16]+size-1)%size;hist[o[16]]=a;o[17]=0;o[18]=0;o[19]=0;o[20]=1;}
    if(o[20]){
        Qint z={o[18],(int)o[19]};
        unsigned j=o[17],limit=j+t[8]<size?j+t[8]:size;
        for(;j<limit;j++)z=qadd(z,qmul(qdecode(hist[(o[16]+j)%size],t[2]),qdecode(t[ST_COEFF+j],t[9])));
        o[17]=j;o[18]=z.mag;o[19]=z.neg;
        if(j==size){
            unsigned flags=0;o[SO_DATA]=qconvert(z,(int)qf(t[1])-(int)qf(t[2])-(int)qf(t[9]),t[1],t[3],t[4],&flags);
            o[SO_VALID]=1;o[20]=0;sflags(o,flags);
        }
    }
    o[SO_READY]=!o[20]&&!o[SO_VALID];
}
static unsigned reverse_bits(unsigned x,unsigned bits_n){unsigned y=0;while(bits_n--){y=(y<<1)|(x&1);x>>=1;}return y;}
static void fft_butterfly(Node *n,uint64_t *o,unsigned lane){
    const uint64_t *t=n->table;uint64_t *data=o+ST_BUFFER,f=t[1],twfmt=32|(30<<8)|(1<<16);
    unsigned half=1u<<o[17],size=t[5],j=lane%half,k=(lane/half)*2*half+j,other=k+half;
    unsigned tw=j*size/(2*half);int64_t c=qsmall(t[ST_COEFF+2*tw],twfmt),d=qsmall(t[ST_COEFF+2*tw+1],twfmt);
    int64_t a=qsmall(data[2*k],f),b=qsmall(data[2*k+1],f),x=qsmall(data[2*other],f),y=qsmall(data[2*other+1],f);
    int64_t ir=x*c-y*d,iq=x*d+y*c,ar=a*INT64_C(1073741824),aq=b*INT64_C(1073741824);
    unsigned flags=0;
    data[2*k]=qconvert(qint64(ar+ir),-31,f,t[3],t[4],&flags);
    data[2*k+1]=qconvert(qint64(aq+iq),-31,f,t[3],t[4],&flags);
    data[2*other]=qconvert(qint64(ar-ir),-31,f,t[3],t[4],&flags);
    data[2*other+1]=qconvert(qint64(aq-iq),-31,f,t[3],t[4],&flags);
    o[20]|=flags;
}
static void stream_fft(Node *n,uint64_t *o,int put,int take,uint64_t a,uint64_t b){
    const uint64_t *t=n->table;uint64_t *buf=o+ST_BUFFER;unsigned size=t[5];
    /* 16 mode: 0 fill,1 butterfly schedule,2 drain; 17 stage; 18 index. */
    if(o[16]==0){
        if(put){unsigned j=reverse_bits(o[18]++,t[7]);buf[2*j]=a;buf[2*j+1]=b;
            if(o[18]==size){o[16]=1;o[17]=o[18]=o[20]=0;}}
    }else if(o[16]==1){
        unsigned end=o[18]+t[8];for(unsigned lane=o[18];lane<end;lane++)fft_butterfly(n,o,lane);
        o[18]=end;if(end==size/2){o[18]=0;if(++o[17]==t[7]){o[16]=2;sflags(o,o[20]);}}
    }else if(take){
        if(++o[18]==size){o[16]=0;o[18]=0;}
    }
    o[SO_READY]=o[16]==0;o[SO_BUSY]=o[16]!=0;o[SO_VALID]=o[16]==2;o[SO_LAST]=o[SO_VALID]&&o[18]==size-1;
    if(o[SO_VALID]){o[SO_DATA]=buf[2*o[18]];o[SO_Q]=buf[2*o[18]+1];}
}
static uint64_t stream_pid(Node *n,uint64_t *o,uint64_t a,unsigned *flags){
    const uint64_t *t=n->table;uint64_t f=t[1],cf=t[9];unsigned shift=qf(cf);
    Qint error=qdecode(a,f),prev=qdecode(o[16],f),old=qdecode(o[17],f);
    Qint prop=qright(qmul(error,qdecode(t[ST_COEFF],cf)),shift,t[3],flags);
    Qint inc=qright(qmul(error,qdecode(t[ST_COEFF+1],cf)),shift,t[3],flags);
    Qint deriv=qright(qmul(o[18]?qadd(error,qneg(prev)):(Qint){0,0},qdecode(t[ST_COEFF+2],cf)),shift,t[3],flags);
    Qint pd=qadd(prop,deriv),candidate=qadd(old,inc),sum=qadd(pd,candidate);
    if(qover(sum,f)&&sum.neg==inc.neg&&inc.mag){*flags|=Q_OVER;sum=qadd(pd,old);}
    else{o[17]=qword(candidate,f,0,0,flags);sum=qadd(pd,qdecode(o[17],f));}
    o[16]=a;o[18]=1;return qword(sum,f,0,0,flags);
}
static void stream_dsp(Sim *s,Node *n,uint64_t *o,int put,int take,uint64_t a){
    const uint64_t *t=n->table;uint64_t f=t[1];
    if(take)o[SO_VALID]=0;
    switch(t[0]){
    case ST_FFT:stream_fft(n,o,put,take,a,sinput(s,n,SI_B));return;
    case ST_FIR:stream_fir(n,o,put,a);return;
    case ST_CORDIC:cordic(n,o,put,(uint32_t)a);return;
    case ST_DDS:cordic(n,o,put,(uint32_t)o[16]);if(put)o[16]=(o[16]+a)&UINT32_MAX;return;
    case ST_DECIM:case ST_INTERP:stream_cic(n,o,put,a);return;
    default:break;
    }
    if(put){
        unsigned flags=0;
        switch(t[0]){
        case ST_COMPLEX:{
            Qint x=qdecode(a,f),y=qdecode(sinput(s,n,SI_B),f),u=qdecode(sinput(s,n,SI_C),f),v=qdecode(sinput(s,n,SI_D),f);
            o[SO_DATA]=qconvert(qadd(qmul(x,u),qneg(qmul(y,v))),-(int)qf(f),f,t[3],t[4],&flags);
            o[SO_Q]=qconvert(qadd(qmul(x,v),qmul(y,u)),-(int)qf(f),f,t[3],t[4],&flags);sflags(o,flags);break;}
        case ST_PID:o[SO_DATA]=stream_pid(n,o,a,&flags);sflags(o,flags);break;
        default:break;
        }
        o[SO_VALID]=1;
    }
    o[SO_READY]=!o[SO_VALID];
}
