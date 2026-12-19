/* Analytic sources and sampled external blocks; no RF carrier tick loop. */
#define TAU 6.283185307179586476925286766559
static uint64_t addmod(uint64_t a,uint64_t b,uint64_t m){return a>=m-b?a-(m-b):a+b;}
static uint64_t mulmod(uint64_t a,uint64_t b,uint64_t m){
    a%=m;b%=m;
    if(!b||a<=UINT64_MAX/b)return a*b%m;
    uint64_t r=0;
    while(b){if(b&1)r=addmod(r,a,m);a=addmod(a,a,m);b>>=1;}
    return r;
}
static double cycle(double x){return x-floor(x);}
static double wave(uint64_t kind,double phase,double duty){
    phase=cycle(phase);
    switch(kind){
        case 1:case 4:return phase<duty?1:-1;
        case 2:return 1-4*fabs(phase-.5);
        case 3:return 2*phase-1;
        default:return sin(TAU*phase);
    }
}
static uint64_t mix64(uint64_t z){
    z=(z^(z>>30))*UINT64_C(0xbf58476d1ce4e5b9);
    z=(z^(z>>27))*UINT64_C(0x94d049bb133111eb);
    return z^(z>>31);
}
static double uniform(uint64_t z){return (double)(mix64(z)>>11)*0x1p-53;}
static double converter_noise(Storage *m,const uint64_t *p){
    if(real(p[4])==0)return 0;
    uint64_t key=p[5]+UINT64_C(0x9e3779b97f4a7c15)*++m->aux;
    return real(p[4])*sqrt(-2*log(1-uniform(key)))*cos(TAU*uniform(key^UINT64_C(0xd1b54a32d192ed03)));
}
static uint64_t queue_value(Storage *m,uint64_t v,uint64_t initial){
    if(!m->depth)return v;
    uint64_t out=m->count<m->depth?initial:m->words[m->write];
    m->words[m->write]=v;m->write=(m->write+1)%m->depth;
    if(m->count<m->depth)m->count++;
    return out;
}
static uint64_t rf_compute(Sim *s,size_t i,uint64_t a,uint64_t b,uint64_t old){
    Node *n=&s->nodes[i];Storage *m=&s->storage[i];const uint64_t *p=n->table;
    double x=real(a),y=real(b),z=real(value(s,n->c)),r=0,q=0;
    switch(n->kind){
        case GENERATOR: {
            if(s->time<n->half_rem)return p[1];
            uint64_t t=s->time-n->half_rem;
            double phase=(double)mulmod(t,n->period,n->first)/(double)n->first;
            if(n->param==5){
                long double u=(long double)t*1e-12L,d=(long double)n->half*1e-12L;
                long double h=fminl(u,d),df=real(p[5])-real(p[4]);
                phase=(double)fmodl((long double)real(p[4])*u+df*(h*h/(2*d)+fmaxl(0,u-d)),1);
            }
            return bits(real(p[1])+real(p[0])*wave(n->param,phase+real(p[2])/TAU,real(p[3])));
        }
        case WAVEFORM:{
            size_t lo=0,hi=(size_t)n->param;
            while(lo+1<hi){size_t mid=lo+(hi-lo)/2;if(p[mid*2]<=s->time)lo=mid;else hi=mid;}
            if(!n->frac_bits||hi==n->param||s->time<=p[lo*2])return p[lo*2+1];
            double f=(double)(s->time-p[2*lo])/(double)(p[2*hi]-p[2*lo]);
            return bits((1-f)*real(p[2*lo+1])+f*real(p[2*hi+1]));
        }
        case MODULATOR:{
            /* Frequency command held from prior edge, phase continuous. */
            double elapsed=(double)(s->time-m->aux)*1e-12;
            double freq=m->count?real(m->held_b):real(p[4]);
            double phase=cycle(real(m->held_a)+freq*elapsed);
            m->aux=s->time;m->held_a=bits(phase);m->held_b=bits(real(p[4])+y);m->count=1;
            return bits(real(p[1])+x*real(p[0])*wave(n->param,phase+(z+real(p[2]))/TAU,real(p[3])));
        }
        case NOISE:{
            uint64_t key=n->param+UINT64_C(0x9e3779b97f4a7c15)*(++m->aux);
            double u=uniform(key),v=uniform(key^UINT64_C(0xd1b54a32d192ed03));
            double w=n->frac_bits?sqrt(-2*log(1-u))*cos(TAU*v):2*u-1;
            return bits(real(p[1])+real(p[0])*w);
        }
        case REAL_DELAY:return queue_value(m,a,n->init);
        case REAL_FIR:{
            m->words[m->write]=a;size_t at=m->write;
            for(size_t k=0;k<m->depth;k++){r+=real(m->words[at])*real(p[k]);at=at?at-1:m->depth-1;}
            m->write=(m->write+1)%m->depth;return bits(r);
        }
        case REAL_IIR:{
            size_t ncoef=m->depth;
            double result=real(p[0])*x+real(m->words[0]);
            for(size_t j=0;j+1<ncoef;j++){double v=real(m->words[j+1])+real(p[j+1])*x-real(p[ncoef+j+1])*result;if(!isfinite(v))return bits(NAN);m->words[j]=bits(v);}
            m->words[ncoef-1]=bits(0);
            return bits(result);
        }
        case SAMPLED_ADC:{
            uint64_t mask=n->mask;
            double voltage=x*real(p[2])+real(p[3])+converter_noise(m,p);
            if(!isfinite(voltage)){
                if(s->bad==SIZE_MAX){s->bad=i;s->bad_time=s->time;}return old;}
            double normalized=(voltage-real(p[0]))/(real(p[1])-real(p[0]));
            double scaled=normalized*(double)mask,whole=floor(scaled);
            uint64_t code=normalized<=0?0:normalized>=1?mask:(uint64_t)whole+(scaled-whole>=.5);
            if(n->frac_bits)code^=UINT64_C(1)<<(n->input_width-1);
            m->held_a=m->count>=m->depth;
            return queue_value(m,code,n->init);
        }
        case SAMPLED_DAC:{
            uint64_t code=a;
            if(n->frac_bits)code^=UINT64_C(1)<<(n->input_width-1);
            double v=real(p[0])+(real(p[1])-real(p[0]))*(double)code/(double)((UINT64_C(1)<<n->input_width)-1);
            double out=v*real(p[2])+real(p[3])+converter_noise(m,p);
            if(!isfinite(out)){if(s->bad==SIZE_MAX){s->bad=i;s->bad_time=s->time;}return bits(NAN);}
            return queue_value(m,bits(out),n->init);
        }
        case REAL_CLIP:return bits(fmin(fmax(x,real(p[0])),real(p[1])));
        case REAL_SIN:return bits(sin(x));
        case REAL_COS:return bits(cos(x));
        case REAL_HYPOT:return bits(hypot(x,y));
        case REAL_ATAN2:return bits(atan2(x,y));
        case IQ_MULTIPLY:{double d=real(value(s,n->d));r=x*z-y*d;q=x*d+y*z;break;}
        case IQ_ROTATE:r=x*cos(z)-y*sin(z);q=x*sin(z)+y*cos(z);break;
        case IQ_CONJUGATE:r=x;q=-y;break;
        case IQ_POLAR:r=hypot(x,y);q=atan2(y,x);break;
        case IQ_CARTESIAN:r=x*cos(y);q=x*sin(y);break;
        default:return old;
    }
    if(m->held_a!=bits(q)){m->held_a=bits(q);mark(s,i);}
    return bits(r);
}
