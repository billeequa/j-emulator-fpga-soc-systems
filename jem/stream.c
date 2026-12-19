/* Ready/valid IP. Every transfer samples pre-edge ports; views publish together.
 * The first 16 storage words are outputs; 16..31 are control state. */
enum { ST_REGISTER,ST_FIFO,ST_ASYNC,ST_RAM,ST_COMPLEX,ST_CORDIC,ST_DDS,ST_DECIM,ST_INTERP,ST_FIR,ST_FFT,ST_PID,ST_UART_TX,ST_UART_RX,ST_SPI_MASTER,ST_SPI_SLAVE };
enum { SO_DATA,SO_READY,SO_VALID,SO_Q,SO_LAST,SO_OVERFLOW,SO_INEXACT,SO_BUSY,SO_LEVEL,SO_MOSI,SO_SCLK,SO_CS,SO_MISO,SO_FRAME,SO_OVERRUN,SO_CONFLICT };
enum { SI_A,SI_B,SI_C,SI_D,SI_E,SI_F,SI_VALID,SI_READY,SI_RESET,SI_SCLK,SI_CS };
enum { ST_HEADER=12,ST_COEFF=23,ST_BUFFER=32 };
static uint64_t sinput(Sim *s,const Node *n,unsigned port){
    uint64_t index=n->table[ST_HEADER+port];return index==UINT64_MAX?0:s->v[index];
}
static uint64_t smask(unsigned w){return w==64?UINT64_MAX:(UINT64_C(1)<<w)-1;}
static uint64_t gray(uint64_t v){return v^(v>>1);}
static uint64_t ungray(uint64_t v){uint64_t r=0;for(;v;v>>=1)r^=v;return r;}
static Qint qneg(Qint a){a.neg^=1;return a;}
static Qint qint64(int64_t v){return (Qint){v<0?UINT64_C(0)-(uint64_t)v:(uint64_t)v,v<0};}
static int64_t qsmall(uint64_t v,uint64_t f){Qint q=qdecode(v,f);return q.neg?-(int64_t)q.mag:(int64_t)q.mag;}
static int64_t sar64(int64_t v,unsigned shift){
    if(v>=0)return v>>shift;
    return -(int64_t)(((UINT64_C(0)-(uint64_t)v)+((UINT64_C(1)<<shift)-1))>>shift);
}
static void sflags(uint64_t *o,unsigned flags){o[SO_OVERFLOW]=!!(flags&Q_OVER);o[SO_INEXACT]=!!(flags&Q_INEXACT);}
static void stream_reset(Node *n,Storage *m){
    uint64_t *o=m->words;unsigned op=n->table[0];
    memset(o,0,(op==ST_RAM?ST_BUFFER:m->depth)*sizeof *o);
    if(op!=ST_RAM&&op!=ST_UART_RX&&op!=ST_SPI_SLAVE)o[SO_READY]=1;
    if(op==ST_UART_TX)o[SO_DATA]=1;
    if(op==ST_SPI_MASTER){o[SO_CS]=1;o[SO_SCLK]=n->table[11]>>1;}
    if(op==ST_SPI_SLAVE)o[16]=1; /* previously deselected */
}
static void stream_fifo(Node *n,uint64_t *o,int put,int take,uint64_t a){
    uint64_t size=n->table[5],*buf=o+ST_BUFFER;
    if(take){o[16]=(o[16]+1)%size;o[SO_LEVEL]--;}
    if(put){buf[o[17]]=a;o[17]=(o[17]+1)%size;o[SO_LEVEL]++;}
    o[SO_READY]=o[SO_LEVEL]<size;o[SO_VALID]=o[SO_LEVEL]>0;
    if(o[SO_VALID])o[SO_DATA]=buf[o[16]];
}
static void stream_async(Node *n,uint64_t *o,int wr,int rd,int put,int take,uint64_t a){
    uint64_t size=n->table[5],mask=2*size-1,*buf=o+ST_BUFFER;
    uint64_t wp=o[16],rp=o[17]; /* snapshot both before either domain updates */
    if(wr){
        o[19]=o[18];o[18]=gray(rp);
        if(put){buf[wp&(size-1)]=a;o[16]=(wp+1)&mask;}
        o[SO_READY]=((o[16]-ungray(o[19]))&mask)<size;
    }
    if(rd){
        o[21]=o[20];o[20]=gray(wp);
        if(take)o[17]=(rp+1)&mask;
        o[SO_LEVEL]=(ungray(o[21])-o[17])&mask;
        o[SO_VALID]=o[SO_LEVEL]>0;
        if(o[SO_VALID])o[SO_DATA]=buf[o[17]&(size-1)];
    }
}
static void stream_ram(Sim *s,Node *n,uint64_t *o,int wr,int rd){
    uint64_t size=n->table[5],*buf=o+ST_BUFFER,aa=sinput(s,n,SI_B),ab=sinput(s,n,SI_E);
    int wa=wr&&sinput(s,n,SI_C)&&aa<size,wb=rd&&sinput(s,n,SI_F)&&ab<size;
    if(wr)o[SO_DATA]=aa<size?buf[aa]:0;
    if(rd)o[SO_Q]=ab<size?buf[ab]:0;
    o[SO_CONFLICT]=wa&&wb&&aa==ab;
    if(wb)buf[ab]=sinput(s,n,SI_D);
    if(wa)buf[aa]=sinput(s,n,SI_A); /* deterministic A priority */
}
#include "stream_dsp.c"
#include "serial.c"
static uint64_t stream_compute(Sim *s,size_t i){
    Node *n=&s->nodes[i];Storage *m=&s->storage[i];uint64_t *o=m->words;const uint64_t *t=n->table;
    int wr=s->rise[n->clk],rd=n->clk2>=0?s->rise[n->clk2]:wr;
    if(sinput(s,n,SI_RESET)){
        /* Power-up initializes both domains. A synchronous reset only changes
         * registers belonging to a domain that has a rising edge now. */
        if(t[0]==ST_RAM){
            if(wr)o[SO_DATA]=0;
            if(rd)o[SO_Q]=0;
            o[SO_CONFLICT]=0;
        }else if(t[0]==ST_ASYNC){
            if(wr){
                o[16]=o[18]=o[19]=0; /* write pointer and synchronized read pointer */
                o[SO_READY]=1;
            }
            if(rd){
                o[17]=o[20]=o[21]=0; /* read pointer and synchronized write pointer */
                o[SO_DATA]=o[SO_LEVEL]=o[SO_VALID]=0;
            }
        }else stream_reset(n,m);
        mark(s,i);return o[SO_DATA];
    }
    int put=wr&&o[SO_READY]&&sinput(s,n,SI_VALID);
    int take=rd&&o[SO_VALID]&&sinput(s,n,SI_READY);
    uint64_t a=sinput(s,n,SI_A);
    switch(t[0]){
    case ST_REGISTER:case ST_FIFO:stream_fifo(n,o,put,take,a);break;
    case ST_ASYNC:stream_async(n,o,wr,rd,put,take,a);break;
    case ST_RAM:stream_ram(s,n,o,wr,rd);break;
    case ST_UART_TX:uart_tx(n,o,put,a);break;
    case ST_UART_RX:uart_rx(n,o,take,a);break;
    case ST_SPI_MASTER:spi_master(n,o,put,take,a,sinput(s,n,SI_B));break;
    case ST_SPI_SLAVE:spi_slave(n,o,take,a,sinput(s,n,SI_B),sinput(s,n,SI_SCLK),sinput(s,n,SI_CS));break;
    default:stream_dsp(s,n,o,put,take,a);break;
    }
    mark(s,i);return o[SO_DATA];
}
